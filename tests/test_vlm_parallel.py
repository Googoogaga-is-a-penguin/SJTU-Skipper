from __future__ import annotations

import io
import json
import threading
from itertools import count
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from core.scheduler import GroupChannel, PhaseWorkspace, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.vlm.plugin import VideoFrame, VLMPlugin
from tests.support import FakeLLM, FakeSettings, plugin_context


@pytest.fixture(autouse=True)
def progress_clock(monkeypatch):
    ticks = count(1)
    monkeypatch.setattr(
        "core.scheduler.models.time",
        SimpleNamespace(monotonic=lambda: next(ticks)),
    )


def image_bytes():
    buffer = io.BytesIO()
    Image.fromarray(np.zeros((12, 16), dtype=np.uint8)).save(buffer, format="JPEG")
    return buffer.getvalue()


def context(workspace):
    return StepContext(
        "lecture",
        "prepare",
        "vlm_0000",
        "vlm_0000",
        workspace,
        GroupChannel(),
        CancellationEvent(),
    )


@pytest.mark.parametrize("quota", [2, 8])
def test_recording_uses_reserved_requests_and_commits_in_time_order(
    tmp_path, monkeypatch, quota
):
    barrier = threading.Barrier(quota)
    later = threading.Event()
    lock = threading.Lock()
    requests = []
    payloads = []
    active = maximum = 0

    class LLM:
        def register_role(self, *args, **kwargs):
            pass

        def call(self, method, **params):
            nonlocal active, maximum
            start = int(params["session_id"].rsplit("-", 1)[1]) // 1_000_000_000
            with lock:
                requests.append(params["session_id"])
                payloads.append(
                    {"id": params["session_id"], "method": method, "params": params}
                )
                active += 1
                maximum = max(maximum, active)
            try:
                barrier.wait(timeout=3)
                if start == 0:
                    assert later.wait(3)
                else:
                    later.set()
                return {"content": f"Theorem {start}", "finish_reason": "stop"}
            finally:
                with lock:
                    active -= 1

        def cancel(self, request):
            pass

    llm = LLM()
    plugin = VLMPlugin()
    ctx = plugin_context(
        tmp_path,
        "vlm",
        services={"settings": FakeSettings(), "llm": llm},
    )
    plugin.setup(ctx)
    jpeg = image_bytes()

    def prepare(ctx, frames, name):
        target = ctx.workspace.path(name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(jpeg)
        return jpeg, np.zeros((3, 4, 8), dtype=np.float32), name

    monkeypatch.setattr(plugin, "_prepare", prepare)

    def read_video(*args, **kwargs):
        for second in range(8):
            yield VideoFrame(np.zeros((12, 16), dtype=np.uint8), second)

    monkeypatch.setattr("plugins.input.sources.read_video", read_video)
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm_0000") as workspace:
            workspace.path("media.json").write_text(
                json.dumps(
                    {
                        "parts": [
                            {
                                "path": "video.mkv",
                                "start": 0,
                                "end": 8,
                                "media_start": 0,
                            }
                        ],
                        "window_seconds": 1,
                    }
                )
            )
            step_ctx = context(workspace)
            plugin.prepare_vlm_chunk(step_ctx, 0, 8)
            step_ctx = context(workspace)
            step_ctx.quota = {"llm": quota}
            step_ctx.progress_reporter = progress.append
            plugin.run_vlm_chunk(step_ctx, 0, 8)
            records = [
                json.loads(line)
                for line in workspace.path("vlm/vlm_0000.jsonl")
                .read_text()
                .splitlines()
            ]
        assert maximum == quota
        assert len(set(requests)) == 8
        for payload in payloads:
            assert payload["method"] == "generate"
            assert payload["id"] == payload["params"]["session_id"]
            assert payload["params"]["role"] == "board_recognition"
            assert payload["params"]["class_id"] == "lecture"
            assert payload["params"]["temperature"] == 0.1
        assert [row["start"] for row in records] == list(range(8))
        assert [row["text"] for row in records] == [f"Theorem {i}" for i in range(8)]
        assert plugin._requests == set()
        assert progress == [
            {"completed": value, "total": 8, "unit": "seconds"} for value in range(9)
        ]
    finally:
        plugin.teardown()


def test_live_images_keep_each_window_and_local_deduplication(tmp_path):
    class LLM:
        def register_role(self, *args, **kwargs):
            pass

        def call(self, method, **params):
            return {"content": "Shared theorem", "finish_reason": "stop"}

        def cancel(self, request):
            pass

    plugin = VLMPlugin()
    plugin_ctx = plugin_context(
        tmp_path,
        "vlm",
        services={
            "settings": FakeSettings({"vlm.fusion": False}),
            "llm": LLM(),
        },
    )
    plugin.setup(plugin_ctx)
    updates = []

    def emit(kind, **payload):
        if kind == "vlm.updated":
            assert (
                PhaseWorkspace(tmp_path, "lecture", "prepare")
                .resolve("visual.jsonl")
                .is_file()
            )
            updates.append(payload)

    plugin_ctx.events.emit = emit
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm_0000") as workspace:
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            channel = ctx.channel.channel("video", maxsize=2)
            image = np.zeros((12, 16), dtype=np.uint8)
            for start in range(2):
                channel.put(
                    {"start": start, "end": start + 1, "frames": [(start, image)]}
                )
            channel.close()
            plugin.run_vlm_live(ctx)
            records = [
                json.loads(line)
                for line in workspace.path("visual.jsonl").read_text().splitlines()
            ]
        assert [row["start"] for row in records] == [0]
        phase = PhaseWorkspace(tmp_path, "lecture", "prepare")
        assert (
            phase.resolve(records[0]["image_path"]).read_bytes().startswith(b"\xff\xd8")
        )
        assert phase.resolve("vlm/vlm_0000/00000001.jpg").is_file()
        assert updates == [
            {"class_id": "lecture", "end": 1, "final": False},
            {"class_id": "lecture", "end": 2, "final": False},
            {"class_id": "lecture", "end": 2, "final": True},
        ]
        assert progress == [
            {"completed": 0, "total": 0, "unit": "seconds"},
            {"completed": 0, "total": 1, "unit": "seconds"},
            {"completed": 1, "total": 1, "unit": "seconds"},
            {"completed": 1, "total": 2, "unit": "seconds"},
            {"completed": 2, "total": 2, "unit": "seconds"},
        ]
    finally:
        plugin.teardown()


def test_merge_removes_cross_chunk_duplicates_in_time_order():
    plugin = VLMPlugin()
    from plugins.vlm.plugin import _VLM_SETTINGS

    settings = FakeSettings(specs=_VLM_SETTINGS)
    plugin._setting = settings.get
    rows = [
        {
            "start": 20,
            "end": 30,
            "text": "Shared theorem\n\nNew theorem",
            "image_path": "b.jpg",
        },
        {"start": 0, "end": 10, "text": "Shared theorem", "image_path": "a.jpg"},
    ]
    assert plugin.merge_records(rows) == [
        {"start": 0, "end": 10, "text": "Shared theorem", "image_path": "a.jpg"},
        {"start": 20, "end": 30, "text": "New theorem", "image_path": "b.jpg"},
    ]
    settings.set("vlm.history_windows", 0)
    assert plugin.merge_records(rows)[1]["text"] == rows[0]["text"]


def test_live_empty_eof_commits_log_before_final_readiness(tmp_path):
    plugin = VLMPlugin()
    updates = []

    def emit(kind, **payload):
        assert kind == "vlm.updated"
        assert (
            PhaseWorkspace(tmp_path, "lecture", "prepare")
            .resolve("visual.jsonl")
            .read_text()
            == ""
        )
        updates.append(payload)

    plugin._ctx = SimpleNamespace(events=SimpleNamespace(emit=emit))
    progress = []
    with StepWorkspace(tmp_path, "lecture", "prepare", "vlm_0000") as workspace:
        ctx = context(workspace)
        ctx.progress_reporter = progress.append
        ctx.channel.channel("video", maxsize=2).close()
        plugin.run_vlm_live(ctx)
    assert updates == [{"class_id": "lecture", "end": 0, "final": True}]
    assert progress[-1] == {"completed": 0, "total": 0, "unit": "seconds"}


@pytest.mark.parametrize("blank", [False, True])
def test_recording_empty_windows_advance_processed_time(tmp_path, monkeypatch, blank):
    class LLM:
        def register_role(self, *args, **kwargs):
            pass

        def call(self, *args, **kwargs):
            return {"content": "", "finish_reason": "stop"}

        def cancel(self, request):
            pass

    plugin = VLMPlugin()
    plugin.setup(
        plugin_context(
            tmp_path,
            "vlm",
            services={
                "settings": FakeSettings({"vlm.fusion": False}),
                "llm": LLM(),
            },
        )
    )
    image = np.zeros((12, 16), dtype=np.uint8)

    def windows(*args):
        for start, end in ((10, 11), (11, 11.5)):
            yield start, end, [VideoFrame(image, start)] if blank else []

    monkeypatch.setattr(plugin, "_windows", windows)
    requested = []
    request = plugin._request

    def recognize(ctx, start, end, prepared, board):
        requested.append((start, end))
        return request(ctx, start, end, prepared, board)

    monkeypatch.setattr(plugin, "_request", recognize)
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm_0000") as workspace:
            workspace.path("media.json").write_text('{"window_seconds": 1}')
            ctx = context(workspace)
            plugin.prepare_vlm_chunk(ctx, 10, 11.5)
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            plugin.run_vlm_chunk(ctx, 10, 11.5)
            assert workspace.path("vlm/vlm_0000.jsonl").read_text() == ""
        assert requested == ([(10, 11), (11, 11.5)] if blank else [])
        assert progress == [
            {"completed": value, "total": 1.5, "unit": "seconds"}
            for value in (0, 1, 1.5)
        ]
    finally:
        plugin.teardown()


@pytest.mark.parametrize("live", [False, True])
def test_thinking_loop_skips_window_and_continues(tmp_path, monkeypatch, live):
    llm = FakeLLM(
        [
            {
                "error": {"code": "thinking_loop", "message": "Repeated reasoning"},
                "content": "Incomplete theorem",
                "finish_reason": "error",
            },
            {"content": "Next theorem", "finish_reason": "stop"},
        ]
    )
    plugin = VLMPlugin()
    plugin.setup(
        plugin_context(
            tmp_path,
            "vlm",
            services={"settings": FakeSettings({"vlm.fusion": False}), "llm": llm},
        )
    )
    image = np.zeros((12, 16), dtype=np.uint8)

    def windows(*args):
        for start in range(2):
            yield start, start + 1, [VideoFrame(image, start)]

    monkeypatch.setattr(plugin, "_windows", windows)
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm_0000") as workspace:
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            if live:
                channel = ctx.channel.channel("video", maxsize=2)
                for start in range(2):
                    channel.put(
                        {"start": start, "end": start + 1, "frames": [(start, image)]}
                    )
                channel.close()
                plugin.run_vlm_live(ctx)
                name = "visual.jsonl"
            else:
                workspace.path("media.json").write_text('{"window_seconds": 1}')
                plugin.prepare_vlm_chunk(ctx, 0, 2)
                progress.clear()
                ctx = context(workspace)
                ctx.progress_reporter = progress.append
                plugin.run_vlm_chunk(ctx, 0, 2)
                name = "vlm/vlm_0000.jsonl"
            records = [
                json.loads(line)
                for line in workspace.path(name).read_text().splitlines()
            ]
            assert [(row["start"], row["end"], row["text"]) for row in records] == [
                (1, 2, "Next theorem")
            ]
            assert not ctx.is_cancelled()
        assert plugin._requests == set()
        assert [row["completed"] for row in progress] == (
            [0, 0, 1, 1, 2] if live else [0, 1, 2]
        )
        assert progress[-1] == {"completed": 2, "total": 2, "unit": "seconds"}
        if live:
            records = [
                json.loads(line)
                for line in PhaseWorkspace(tmp_path, "lecture", "prepare")
                .resolve("visual.jsonl")
                .read_text()
                .splitlines()
            ]
            assert [row["text"] for row in records] == ["Next theorem"]
    finally:
        plugin.teardown()


def test_preparation_uses_lossless_last_frame_for_features_and_final_jpeg(tmp_path):
    from plugins.vlm.fusion import extract_chalk_grid_features

    plugin = VLMPlugin()
    plugin._setting = FakeSettings({"vlm.fusion": False}).get
    image = np.random.default_rng(73).integers(0, 256, (67, 91), dtype=np.uint8)
    frames = [VideoFrame(np.zeros_like(image), 0), VideoFrame(image, 1)]
    ctx = SimpleNamespace(workspace=SimpleNamespace(path=lambda name: tmp_path / name))

    data, features, name = plugin._prepare(ctx, frames, "board.jpg")

    np.testing.assert_array_equal(
        features, extract_chalk_grid_features(image, is_binary_mask=False)
    )
    expected = io.BytesIO()
    Image.fromarray(image).save(expected, format="JPEG", quality=92)
    assert data == expected.getvalue()
    assert (tmp_path / name).read_bytes() == data
