from __future__ import annotations

import io
import json
import shutil
import subprocess
import threading
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from core.scheduler import GroupChannel, PhaseWorkspace, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.vlm.plugin import VideoFrame, VlmPlugin
from tests.support import FakeSettings, plugin_context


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
    plugin = VlmPlugin()
    ctx = plugin_context(
        tmp_path,
        "vlm",
        services={"settings": FakeSettings(), "llm": llm},
    )
    step = SimpleNamespace(id="vlm_0000", quota={"llm": quota})
    ctx.scheduler.snapshot = lambda: SimpleNamespace(
        phases=[
            SimpleNamespace(
                class_id="lecture",
                phase="prepare",
                groups=[
                    SimpleNamespace(steps=[step]),
                ],
            ),
        ]
    )
    plugin.setup(ctx)
    jpeg = image_bytes()
    monkeypatch.setattr(
        plugin, "_prepare", lambda ctx, frames, name: (jpeg, None, name)
    )

    def read_video(*args, **kwargs):
        for second in range(8):
            yield VideoFrame(jpeg, second)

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
        if shutil.which("bun") is None:
            pytest.skip("Bun is required for IPC validation")
        subprocess.run(
            [
                "bun",
                "-e",
                (
                    "import {ipcRequestSchema,validate} from './src/agent_runtime/schemas.ts';"
                    "for(const request of await Bun.stdin.json()){"
                    "validate(ipcRequestSchema,request,'VLM request');"
                    "validate(ipcRequestSchema,{id:'cancel',method:'cancel',params:{session_id:request.params.session_id}},'cancel');}"
                ),
            ],
            input=json.dumps(payloads),
            text=True,
            capture_output=True,
            check=True,
            cwd=Path(__file__).resolve().parents[1],
        )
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

    plugin = VlmPlugin()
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
            jpeg = image_bytes()
            for start in range(2):
                channel.put(
                    {"start": start, "end": start + 1, "frames": [(start, jpeg)]}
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
    plugin = VlmPlugin()
    plugin._setting = lambda key, default=None: default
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
    plugin._setting = lambda key, default=None: (
        0 if key == "vlm.history_windows" else default
    )
    assert plugin.merge_records(rows)[1]["text"] == rows[0]["text"]


def test_live_empty_eof_commits_log_before_final_readiness(tmp_path):
    plugin = VlmPlugin()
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

    plugin = VlmPlugin()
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
    jpeg = image_bytes()

    def windows(*args):
        for start, end in ((10, 11), (11, 11.5)):
            yield start, end, [VideoFrame(jpeg, start)] if blank else []

    monkeypatch.setattr(plugin, "_windows", windows)
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "vlm_0000") as workspace:
            workspace.path("media.json").write_text("{}")
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            plugin.run_vlm_chunk(ctx, 10, 11.5)
            assert workspace.path("vlm/vlm_0000.jsonl").read_text() == ""
        assert progress == [
            {"completed": value, "total": 1.5, "unit": "seconds"}
            for value in (0, 1, 1.5)
        ]
    finally:
        plugin.teardown()
