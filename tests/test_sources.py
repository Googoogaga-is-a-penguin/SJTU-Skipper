import io
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from core.scheduler import EOF, GroupChannel
from plugins.input.sources import FFmpegSource, SourceSpec, _video_frames, read_video


def test_video_frames_keep_pixels_and_dimensions():
    cancel = threading.Event()
    ctx = SimpleNamespace(is_cancelled=cancel.is_set)
    payload = b"P5\n3 2\n255\n" + bytes(range(6)) + b"P5\n2 1\n255\n\x00\xff"

    class Stream(io.BytesIO):
        def readinto(self, target):
            return super().readinto(target[:2])

    frames = list(_video_frames(Stream(payload), ctx))
    np.testing.assert_array_equal(frames[0], [[0, 1, 2], [3, 4, 5]])
    np.testing.assert_array_equal(frames[1], [[0, 255]])
    assert frames[0].dtype == np.uint8


@pytest.mark.parametrize(
    "payload", [b"bad\n", b"P5\n2 2\n65535\n", b"P5\n2 2\n255\n\x00"]
)
def test_video_frames_reject_incomplete_output(payload):
    with pytest.raises(OSError):
        list(
            _video_frames(
                io.BytesIO(payload), SimpleNamespace(is_cancelled=lambda: False)
            )
        )


def test_read_video_preserves_timeline_offset(monkeypatch):
    seen = []
    images = [np.zeros((2, 3), dtype=np.uint8), np.full((2, 3), 255, dtype=np.uint8)]

    def decode(command, ctx, *, video):
        seen.extend(command)
        yield from images

    monkeypatch.setattr("plugins.input.sources._decode", decode)
    frames = list(read_video("part.mp4", 2, 1, offset=12, fps=2, ctx=None))
    assert [frame.timestamp for frame in frames] == [12, 12.5]
    assert all(frame.data is image for frame, image in zip(frames, images))
    assert seen[seen.index("-ss") + 1] == "2"
    assert seen[seen.index("-t") + 1] == "1"


def test_audio_source_keeps_subsecond_tail_and_closes_channel(monkeypatch):
    cancel = threading.Event()
    ctx = SimpleNamespace(
        channel=GroupChannel(), cancel_event=cancel, is_cancelled=cancel.is_set
    )
    pcm = b"\x01\x00" * 4800
    process = SimpleNamespace(stdout=io.BytesIO(pcm), wait=lambda: 0)
    source = FFmpegSource(
        SourceSpec("part.mp4"), ctx, audio=True, video=False, audio_seconds=0.5
    )
    monkeypatch.setattr(source, "_process", lambda command: process)
    source._audio()
    channel = ctx.channel.channel("audio")
    items = []
    while (item := channel.get(cancel)) is not EOF:
        items.append(item)
    assert b"".join(item["pcm"] for item in items) == pcm
    assert [item["start"] for item in items] == pytest.approx([0, 0.2])
    assert [item["end"] for item in items] == pytest.approx([0.2, 0.3])
    assert all(item["sample_rate"] == 16000 for item in items)


def test_closing_video_reader_kills_decoder_and_removes_cancel_callback(monkeypatch):
    from core.scheduler.models import CancellationEvent

    cancel = CancellationEvent()
    stream = io.BytesIO(b"P5\n2 1\n255\n\x00\xff" * 2)

    class Process:
        stdout = stream
        returncode = None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

        def wait(self):
            return self.returncode or 0

    process = Process()
    monkeypatch.setattr(
        "plugins.input.sources.subprocess.Popen", lambda *a, **kw: process
    )
    ctx = SimpleNamespace(is_cancelled=cancel.is_set, on_cancel=cancel.on_cancel)
    frames = read_video("part.mp4", 0, 1, offset=0, fps=2, ctx=ctx)
    assert next(frames).timestamp == 0
    frames.close()
    assert process.returncode == -9
    assert stream.closed
    assert cancel._callbacks == []


def test_live_video_keeps_pixels_and_tail(monkeypatch):
    cancel = threading.Event()
    ctx = SimpleNamespace(
        channel=GroupChannel(),
        cancel_event=cancel,
        is_cancelled=cancel.is_set,
        report_progress=lambda *args, **kwargs: None,
    )
    pixels = b"\x00\x11\xff"
    process = SimpleNamespace(
        stdout=io.BytesIO((b"P5\n3 1\n255\n" + pixels) * 3), wait=lambda: 0
    )
    source = FFmpegSource(
        SourceSpec("live"), ctx, audio=False, video=True, fps=2, video_seconds=1
    )
    monkeypatch.setattr(source, "_process", lambda command: process)
    source._video()
    channel = ctx.channel.channel("video")
    first, tail = channel.get(cancel), channel.get(cancel)
    assert [(first["start"], first["end"]), (tail["start"], tail["end"])] == [
        (0, 1),
        (1, 1.5),
    ]
    for item in [first, tail]:
        for _, frame in item["frames"]:
            np.testing.assert_array_equal(frame, [[0, 17, 255]])
    assert channel.get(cancel) is EOF


def test_live_video_flags_apply_to_the_input():
    from plugins.input.ffmpeg import build_video_cmd

    command = build_video_cmd("live.flv", live=True)
    assert command.index("-fflags") < command.index("-i")
    assert command.index("-probesize") < command.index("-i")
    assert command.index("-an") > command.index("-i")


def test_audio_reader_limits_decoder_tail_and_closes(monkeypatch):
    from plugins.input.sources import read_audio

    closed = []

    def decode(command, ctx):
        try:
            yield b"\x01"
            yield b"\x00" * 1000
        finally:
            closed.append(True)

    monkeypatch.setattr("plugins.input.sources._decode", decode)
    audio = b"".join(read_audio("part.mp4", 0, 0.01, ctx=None))
    assert len(audio) == 320
    assert closed == [True]
