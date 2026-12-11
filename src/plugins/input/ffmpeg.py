from __future__ import annotations


def _append_http_headers(cmd: list[str], headers: dict[str, str] | None) -> None:
    """Append HTTP-only ffmpeg options as a single ``-headers`` blob."""

    if not headers:
        return
    blob = "\r\n".join(f"{key}: {value}" for key, value in headers.items()) + "\r\n"
    cmd.extend(["-headers", blob])
    ua = headers.get("User-Agent") or headers.get("user-agent")
    if ua:
        cmd.extend(["-user_agent", ua])
    ref = headers.get("Referer") or headers.get("referer")
    if ref:
        cmd.extend(["-referer", ref])


def build_audio_cmd(
    url: str,
    *,
    sample_rate: int = 16000,
    channels: int = 1,
    extra_args: list[str] | None = None,
    headers: dict[str, str] | None = None,
) -> list[str]:
    """Build an ffmpeg command that outputs raw s16le PCM on stdout.

    Parameters
    ----------
    url:
        Input URL or file path.
    sample_rate:
        Output sample rate in Hz (default 16000).
    channels:
        Output channel count (default 1, mono).
    extra_args:
        Additional ffmpeg arguments inserted before output spec.
    headers:
        HTTP headers (e.g. ``{"Referer": "…"}``) passed to ffmpeg.
    """
    cmd = ["ffmpeg"]
    _append_http_headers(cmd, headers)
    cmd.extend(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-i",
            url,
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            "-f",
            "s16le",
        ]
    )
    if extra_args:
        cmd.extend(extra_args)
    cmd.append("pipe:1")
    return cmd


def build_video_cmd(
    url: str,
    *,
    fps: float = 1.0,
    width: int = 1280,
    extra_args: list[str] | None = None,
    headers: dict[str, str] | None = None,
    live: bool = False,
) -> list[str]:
    """Build an ffmpeg command that outputs lossless grayscale PGM frames."""

    cmd = ["ffmpeg"]
    _append_http_headers(cmd, headers)
    if live:
        cmd.extend(
            [
                "-fflags",
                "nobuffer",
                "-flags",
                "low_delay",
                "-strict",
                "experimental",
                "-probesize",
                "32",
                "-analyzeduration",
                "0",
            ]
        )
    cmd.extend(
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-i",
            url,
        ]
    )
    video_filter = f"fps={fps}"
    if width > 0:
        video_filter += f",scale={width}:-1"
    cmd.extend(
        [
            "-an",
            "-vf",
            video_filter,
            "-c:v",
            "pgm",
            "-threads",
            "1",
            "-pix_fmt",
            "gray",
            "-f",
            "image2pipe",
        ]
    )
    if extra_args:
        cmd.extend(extra_args)
    cmd.append("pipe:1")
    return cmd


def build_reconnect_args(
    max_retries: int = 10,
    stream: bool = True,
) -> list[str]:
    """FFmpeg reconnect arguments for resilient streaming."""
    return [
        "-reconnect",
        "1",
        "-reconnect_streamed",
        "1",
        "-reconnect_delay_max",
        str(max(1, int(max_retries))),
    ]


def probe_duration(path: str) -> float:
    """Read duration through the byte cache, which controls network timeouts."""

    import json
    import subprocess

    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"Recording duration probe failed: {exc}") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise OSError(f"Recording duration probe exited {proc.returncode}: {detail}")
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
        value = float((data.get("format") or {}).get("duration") or 0.0)
    except (ValueError, TypeError) as exc:
        raise OSError("Recording duration probe returned invalid metadata") from exc
    if value <= 0:
        raise OSError("Recording metadata has no positive duration")
    return value
