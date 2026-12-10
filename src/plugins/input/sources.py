from __future__ import annotations

import subprocess
import threading
from dataclasses import dataclass, field

from core.scheduler import StepContext

from .ffmpeg import build_audio_cmd, build_video_cmd


@dataclass(slots=True)
class SourceSpec:
    url: str
    title: str = ""
    headers: dict[str, str] = field(default_factory=dict)


def read_video(path: str, start: float, duration: float, *, offset: float, fps: float):
    from plugins.vlm.plugin import VideoFrame

    command = build_video_cmd(path, fps=fps, width=0, extra_args=["-t", str(duration)])
    command[command.index("-i") : command.index("-i")] = ["-ss", str(start)]
    result = subprocess.run(command, capture_output=True, check=True)
    return [
        VideoFrame(data, offset + index / fps)
        for index, data in enumerate(_frames(result.stdout))
    ]


def _frames(data: bytes):
    position = 0
    while True:
        begin = data.find(b"\xff\xd8", position)
        if begin < 0:
            return
        end = data.find(b"\xff\xd9", begin + 2)
        if end < 0:
            return
        yield data[begin : end + 2]
        position = end + 2


class FFmpegSource:
    """Send bounded audio and video batches to a group channel."""

    def __init__(
        self,
        spec: SourceSpec,
        ctx: StepContext,
        *,
        audio: bool,
        video: bool,
        audio_seconds: float = 30,
        video_seconds: float = 300,
        fps: float = 4,
    ):
        self.spec = spec
        self.ctx = ctx
        self.audio = audio
        self.video = video
        self.audio_seconds = max(1.0, audio_seconds)
        self.video_seconds = max(1.0, video_seconds)
        self.fps = max(0.1, fps)
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen] = []

    def stop(self):
        with self._lock:
            for process in self._processes:
                if process.poll() is None:
                    process.terminate()
        self.ctx.channel.close_all()

    def _process(self, command):
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        with self._lock:
            self._processes.append(process)
        return process

    def run(self):
        errors: list[Exception] = []

        def run(target):
            try:
                target()
            except (OSError, ValueError, RuntimeError) as exc:
                errors.append(exc)
                self.ctx.cancel_event.set()
                self.stop()

        threads = []
        if self.audio:
            threads.append(threading.Thread(target=run, args=(self._audio,)))
        if self.video:
            threads.append(threading.Thread(target=run, args=(self._video,)))
        for thread in threads:
            thread.start()
        try:
            while any(thread.is_alive() for thread in threads):
                if self.ctx.cancel_event.wait(0.1):
                    self.stop()
                for thread in threads:
                    thread.join(timeout=0.01)
        finally:
            self.stop()
            for thread in threads:
                thread.join()
        if errors:
            raise errors[0]

    def _audio(self):
        channel = self.ctx.channel.channel("audio", maxsize=2)
        process = self._process(
            build_audio_cmd(self.spec.url, headers=self.spec.headers)
        )
        size = round(self.audio_seconds * 16000) * 2
        start = 0.0
        try:
            while not self.ctx.is_cancelled():
                data = bytearray()
                while len(data) < size:
                    chunk = process.stdout.read(size - len(data))
                    if not chunk:
                        break
                    data.extend(chunk)
                if not data:
                    break
                end = start + len(data) / 32000
                if not channel.put(
                    {
                        "pcm": bytes(data),
                        "sample_rate": 16000,
                        "start": start,
                        "end": end,
                    },
                    self.ctx.cancel_event,
                ):
                    break
                start = end
            code = process.wait()
            if code and not self.ctx.is_cancelled():
                raise OSError(f"Audio decoder exited with status {code}")
        finally:
            channel.close()

    def _video(self):
        channel = self.ctx.channel.channel("video", maxsize=2)
        process = self._process(
            build_video_cmd(
                self.spec.url,
                fps=self.fps,
                width=0,
                headers=self.spec.headers,
                live=True,
            )
        )
        buffer = bytearray()
        batch: list[tuple[float, bytes]] = []
        index = 0
        start = 0.0
        try:
            while not self.ctx.is_cancelled():
                data = process.stdout.read(65536)
                if not data:
                    break
                buffer.extend(data)
                while True:
                    begin = buffer.find(b"\xff\xd8")
                    end = buffer.find(b"\xff\xd9", max(0, begin) + 2)
                    if begin < 0 or end < 0:
                        break
                    stamp = index / self.fps
                    batch.append((stamp, bytes(buffer[begin : end + 2])))
                    del buffer[: end + 2]
                    index += 1
                    if index / self.fps - start >= self.video_seconds:
                        if not channel.put(
                            {"frames": batch, "start": start, "end": index / self.fps},
                            self.ctx.cancel_event,
                        ):
                            return
                        batch = []
                        start = index / self.fps
            if batch and not self.ctx.is_cancelled():
                channel.put(
                    {"frames": batch, "start": start, "end": index / self.fps},
                    self.ctx.cancel_event,
                )
            code = process.wait()
            if code and not self.ctx.is_cancelled():
                raise OSError(f"Video decoder exited with status {code}")
        finally:
            channel.close()
