from __future__ import annotations

import json
import subprocess
import threading
from types import SimpleNamespace

import pytest

from core.scheduler import (
    PhaseWorkspace,
    PreparationContext,
    SchedulerEngine,
    StepContext,
)
from core.scheduler.models import CancellationEvent
from plugins.input.plugin import InputPlugin
from tests.support import FakeSettings


def make_plugin(tmp_path):
    plugin = InputPlugin()
    plugin._lock = threading.RLock()
    plugin._closed = False
    plugin._settings = FakeSettings({"prepare.download_chunk_seconds": 5})
    scheduler = SchedulerEngine(tmp_path)
    scheduler.register_pool("input", "download", "Download", default_limit=2)
    scheduler.register_pool("input", "ffmpeg", "Media", default_limit=2)
    plugin._ctx = SimpleNamespace(
        data_dir=tmp_path,
        scheduler=scheduler,
        service=lambda name: None,
        events=SimpleNamespace(emit=lambda *args, **kwargs: None),
    )
    return plugin


def recording_meta():
    return {
        "class_id": "class",
        "sources": ["https://video.test/part.mp4"],
        "videos": ["v1"],
        "parts": [
            {
                "index": 0,
                "url": "https://video.test/part.mp4",
                "start": 0,
                "end": 10,
                "bit_rate": 8000,
            }
        ],
        "download_intervals": [(0, 5), (5, 10)],
        "services": [],
        "chunks_enabled": False,
    }


@pytest.mark.parametrize("failure", [None, "extract", "finalize"])
def test_chunks_share_streaming_source_and_close_cache(tmp_path, monkeypatch, failure):
    plugin = make_plugin(tmp_path)
    starts, commands, handles = [], [], []
    finalized, complete = threading.Event(), threading.Event()

    class Handle:
        input_url = "http://127.0.0.1/cache"
        closed = False
        prefetch = False

        def set_prefetch(self, enabled):
            self.prefetch = enabled

        def wait(self):
            assert self.prefetch
            finalized.set()
            return SimpleNamespace(ok=failure != "finalize", error="cache failed")

        def close(self):
            self.closed = True

    def start(self, url, path, **kwargs):
        starts.append((url, path))
        handle = Handle()
        handles.append(handle)
        kwargs["on_progress"](7, 10)
        kwargs["on_progress"](10, 10)
        return handle

    def run(self, command):
        commands.append(command)
        if failure == "extract":
            raise subprocess.CalledProcessError(1, command)
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr("plugins.input.plugin.MediaDownloader.start", start)
    monkeypatch.setattr(StepContext, "run_process", run)
    engine = plugin._ctx.scheduler
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == "completed"
        else None
    )
    groups = plugin._recording_groups(recording_meta(), None, None)
    engine.create_phase("class", "prepare", groups)
    engine.start()
    try:
        assert complete.wait(2)
    finally:
        engine.stop()
    assert len(starts) == 1
    assert all(
        command[command.index("-i") + 1] == Handle.input_url for command in commands
    )
    assert handles[0].closed
    assert finalized.is_set() == (failure != "extract")
    phase = engine.snapshot().phases[0]
    assert bool(phase.meta.get("cancelled")) == (failure is not None)
    assert phase.meta["progress"]["download"] == {
        "completed": 10,
        "total": 10,
        "unit": "bytes",
    }
    if failure is None:
        for index in range(2):
            manifest = json.loads(
                PhaseWorkspace(tmp_path, "class", "prepare")
                .resolve(f"chunks/media_{index:04d}.json")
                .read_text()
            )
            assert manifest["parts"][0]["end"] - manifest["parts"][0]["start"] == 5
            assert manifest["parts"][0]["media_start"] == index * 5


def test_recording_run_reuses_complete_cache(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    meta = recording_meta()
    cached = plugin._recording_path(meta, 0, meta["sources"][0])
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"complete recording")
    commands = []
    complete = threading.Event()

    def run(self, command):
        commands.append(command)
        return SimpleNamespace(stdout=b"")

    monkeypatch.setattr(StepContext, "run_process", run)
    monkeypatch.setattr(
        "plugins.input.media_cache.MediaCache.start",
        lambda self: pytest.fail("Complete cache must not use the network"),
    )
    engine = plugin._ctx.scheduler
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == "completed"
        else None
    )
    engine.create_phase("class", "prepare", plugin._recording_groups(meta, None, None))
    engine.start()
    try:
        assert complete.wait(2)
    finally:
        engine.stop()
    assert commands
    assert all(command[command.index("-i") + 1] == str(cached) for command in commands)
    assert cached.read_bytes() == b"complete recording"


def test_recording_probe_reuses_cache_with_renewed_signed_url(tmp_path, monkeypatch):
    plugin = make_plugin(tmp_path)
    meta = {
        "class_id": "class",
        "sources": ["https://video.test/part?token=new"],
        "videos": ["v1"],
    }
    path = plugin._recording_path(meta, 0, "https://video.test/part?token=old")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"original media")
    commands = []

    def probe(command):
        commands.append(command)
        return SimpleNamespace(stdout=b'{"format":{"duration":"10","bit_rate":"8000"}}')

    ctx = PreparationContext("class", "prepare", CancellationEvent())
    monkeypatch.setattr(ctx, "run_process", probe)
    plugin._recording_metadata(meta, ctx)
    assert commands[0][-1] == str(path)
    assert meta["duration"] == 10
    assert meta["download_intervals"] == [(0, 5), (5, 10)]


@pytest.mark.parametrize("lanes", [1, 2])
def test_lossless_chunks_keep_audio_and_video_boundaries(tmp_path, lanes):
    import shutil

    from core.scheduler import GroupChannel, StepWorkspace
    from plugins.input.sources import read_audio, read_video

    if shutil.which("ffmpeg") is None:
        pytest.skip("FFmpeg is required")
    source = tmp_path / "source.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=sample_rate=16000",
            "-t",
            "3",
            "-c:v",
            "libx264",
            "-g",
            "20",
            "-threads",
            "1",
            "-c:a",
            "aac",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    plugin = make_plugin(tmp_path)
    plugin._download_lanes = lambda estimate: lanes
    meta = recording_meta()
    meta["parts"][0].update(url=str(source), end=3)
    meta["download_intervals"] = [(0, 1.3), (1.3, 2.7)]
    engine = plugin._ctx.scheduler
    complete = threading.Event()
    engine._on_state_change = lambda state: (
        complete.set()
        if state.phases and state.phases[0].state == "completed"
        else None
    )
    engine.create_phase("class", "prepare", plugin._recording_groups(meta, None, None))
    engine.start()
    try:
        assert complete.wait(3)
    finally:
        engine.stop()
    phase = engine.snapshot().phases[0]
    assert not phase.meta.get("cancelled")
    assert all(not step.error for group in phase.groups for step in group.steps)
    with StepWorkspace(tmp_path, "class", "prepare", "verify") as workspace:
        ctx = StepContext(
            "class",
            "prepare",
            "verify",
            "verify",
            workspace,
            GroupChannel(),
            CancellationEvent(),
        )
        root = PhaseWorkspace(tmp_path, "class", "prepare")
        for index, (start, end) in enumerate(meta["download_intervals"]):
            manifest = json.loads(
                root.resolve(f"chunks/media_{index:04d}.json").read_text()
            )
            assert len(manifest["parts"]) == lanes
            for part in manifest["parts"]:
                path = str(root.resolve(part["path"]))
                duration = part["end"] - part["start"]
                expected_audio = b"".join(
                    read_audio(str(source), part["start"], duration, ctx=ctx)
                )
                audio = b"".join(
                    read_audio(path, part["media_start"], duration, ctx=ctx)
                )
                assert len(audio) == len(expected_audio)
                expected = list(
                    read_video(
                        str(source),
                        part["start"],
                        duration,
                        offset=part["start"],
                        fps=10,
                        ctx=ctx,
                    )
                )
                actual = list(
                    read_video(
                        path,
                        part["media_start"],
                        duration,
                        offset=part["start"],
                        fps=10,
                        ctx=ctx,
                    )
                )
                assert [frame.timestamp for frame in actual] == [
                    frame.timestamp for frame in expected
                ]
                assert [frame.data for frame in actual] == [
                    frame.data for frame in expected
                ]
