import io
import threading
from types import SimpleNamespace

import pytest

from core.scheduler import EOF, GroupChannel
from plugins.input.sources import FFmpegSource, SourceSpec, _frames, read_video


@pytest.mark.parametrize(
    "data,expected",
    [
        (b"garbage", []),
        (b"\xff\xd8partial", []),
        (
            b"junk\xff\xd8one\xff\xd9junk\xff\xd8two\xff\xd9tail",
            [b"\xff\xd8one\xff\xd9", b"\xff\xd8two\xff\xd9"],
        ),
    ],
)
def test_jpeg_splitter_ignores_incomplete_tail(data, expected):
    assert list(_frames(data)) == expected


def test_read_video_preserves_timeline_offset(monkeypatch):
    seen = []

    def decode(command, ctx):
        seen.extend(command)
        yield b"garbage\xff"
        yield b"\xd8one\xff\xd9\xff\xd8two"
        yield b"\xff\xd9"

    monkeypatch.setattr("plugins.input.sources._decode", decode)
    frames = list(read_video("part.mp4", 2, 1, offset=12, fps=2, ctx=None))
    assert [frame.timestamp for frame in frames] == [12, 12.5]
    assert [frame.data for frame in frames] == [
        b"\xff\xd8one\xff\xd9",
        b"\xff\xd8two\xff\xd9",
    ]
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
    stream = io.BytesIO(b"\xff\xd8one\xff\xd9\xff\xd8two\xff\xd9")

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
