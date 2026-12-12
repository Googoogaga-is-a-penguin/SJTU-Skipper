from enum import StrEnum


class SourceKind(StrEnum):
    LIVE = "live"
    RECORDING = "recording"
    URL = "url"
    FILE = "file"


class ProcessingMode(StrEnum):
    LIVE = "live"
    FAST = "fast"
    REALTIME = "realtime"


class MediaKind(StrEnum):
    AUDIO = "audio"
    VIDEO = "video"


class FrameSampler[T]:
    def __init__(self, start: float, end: float, limit: int, *, last_only: bool):
        self.start = start
        self.end = end
        self.limit = limit
        self.last_only = last_only
        self.frames: list[tuple[float, T]] = []
        self._bucket = -1

    def add(self, timestamp: float, frame: T) -> None:
        if self.last_only:
            self.frames[:] = [(timestamp, frame)]
        elif self.limit <= 0:
            self.frames.append((timestamp, frame))
        else:
            bucket = min(
                self.limit - 1,
                int((timestamp - self.start) * self.limit / (self.end - self.start)),
            )
            if bucket > self._bucket:
                self.frames.append((timestamp, frame))
                self._bucket = bucket
