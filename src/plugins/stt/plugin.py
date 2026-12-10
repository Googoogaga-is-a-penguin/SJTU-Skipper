from __future__ import annotations

import io
import json
import subprocess
import threading
import wave
from typing import Any

from core.class_material import read_log
from core.plugin import Plugin, PluginContext
from core.scheduler import EOF, PhaseWorkspace, StepContext
from core.settings_spec import SettingsSpec, SettingType

from . import providers
from .client import DEFAULT_MAX_ATTEMPTS, MAX_ATTEMPTS_SETTING
from .errors import SttError
from .google_cloud import DEFAULT_LOCATION, DEFAULT_MODEL, MODEL_OPTIONS

TRANSCRIPT_LOG = "transcript.jsonl"


class STTService:
    def __init__(self, plugin: STTPlugin) -> None:
        self._plugin = plugin

    def enabled(self) -> bool:
        return self._plugin.enabled()

    def run_stt_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        self._plugin.run_stt_chunk(ctx, start, end)

    def run_stt_live(self, ctx: StepContext) -> None:
        self._plugin.run_stt_live(ctx)

    def get_feed(self, class_id: str) -> dict[str, Any]:
        return self._plugin.get_feed(class_id)


class STTPlugin(Plugin):
    id = "stt"
    requires = ("settings",)
    optional_requires = ("telemetry",)
    provides = ("stt",)

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._lock = threading.Lock()
        self._providers: set[Any] = set()
        self._register_settings()
        ctx.scheduler.register_pool(self.id, "stt", "语音转写", default_limit=8)
        ctx.register_service("stt", STTService(self))

    def teardown(self) -> None:
        with self._lock:
            active = tuple(self._providers)
        for provider in active:
            provider.close()

    def _setting(self, key: str, default: Any = None) -> Any:
        return self._ctx.require("settings").get(key, default)

    def enabled(self) -> bool:
        return bool(self._setting("stt.enabled", True))

    def _register_settings(self) -> None:
        specs = [
            ("enabled", "启用语音转写", SettingType.BOOL, True),
            ("chunk_seconds", "分片时长（秒）", SettingType.INT, 30),
            ("provider", "STT 提供方", SettingType.SELECT, "compatible"),
            ("server_url", "服务地址", SettingType.STRING, "http://127.0.0.1:8766"),
            ("language", "转写语言", SettingType.STRING, "Chinese"),
            ("timeout", "请求超时（秒）", SettingType.FLOAT, 60.0),
            ("google.credentials_json", "Google 凭据 JSON", SettingType.STRING, ""),
            ("google.credentials_file", "凭据文件路径", SettingType.STRING, ""),
            ("google.project_id", "项目 ID", SettingType.STRING, ""),
            ("google.location", "识别区域", SettingType.STRING, DEFAULT_LOCATION),
            ("google.model", "转写模型", SettingType.SELECT, DEFAULT_MODEL),
            ("google.language_code", "语言代码", SettingType.STRING, "cmn-Hans-CN"),
            ("google.enable_punctuation", "自动标点", SettingType.BOOL, True),
        ]
        settings = self._ctx.require("settings")
        for key, label, kind, default in specs:
            options = (
                providers.PROVIDER_OPTIONS
                if key == "provider"
                else MODEL_OPTIONS
                if key == "google.model"
                else ()
            )
            settings.register(
                SettingsSpec(
                    key=f"stt.{key}",
                    label=label,
                    type=kind,
                    default=default,
                    group="STT",
                    options=options,
                )
            )
        settings.register(
            SettingsSpec(
                key=MAX_ATTEMPTS_SETTING,
                label="请求尝试上限（次）",
                type=SettingType.INT,
                default=DEFAULT_MAX_ATTEMPTS,
                group="STT",
            )
        )

    def _transcribe(
        self, ctx: StepContext, pcm: bytes, start: float, rate: int
    ) -> list[dict]:
        if ctx.is_cancelled() or not self.enabled() or not pcm:
            return []
        provider = providers.create_provider(
            str(self._setting("stt.provider", "compatible")),
            get=self._setting,
            timeout=float(self._setting("stt.timeout", 60)),
        )
        with self._lock:
            self._providers.add(provider)
        try:
            limit = max(1, int(float(provider.max_window) * rate)) * 2
            records = []
            for offset in range(0, len(pcm), limit):
                if ctx.is_cancelled():
                    return records
                data = pcm[offset : offset + limit]
                buffer = io.BytesIO()
                with wave.open(buffer, "wb") as wav:
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(rate)
                    wav.writeframes(data)
                result = provider.transcribe(buffer.getvalue(), **provider.metadata(""))
                duration = len(data) / (rate * 2)
                if abs(float(result["duration_ms"]) / 1000 - duration) > 0.002:
                    raise SttError(
                        "The STT service did not process the complete upload."
                    )
                base = start + offset / (rate * 2)
                for segment in result["segments"]:
                    lo = max(0, float(segment["start_ms"]) / 1000)
                    hi = min(duration, float(segment["end_ms"]) / 1000)
                    text = str(segment.get("text") or "").strip()
                    if hi > lo and text:
                        records.append(
                            {"start": base + lo, "end": base + hi, "text": text}
                        )
            return records
        finally:
            with self._lock:
                self._providers.discard(provider)
            provider.close()

    def run_stt_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        manifest = json.loads(ctx.workspace.path("media.json").read_text("utf-8"))
        records = []
        for part in manifest["parts"]:
            lo, hi = max(start, part["start"]), min(end, part["end"])
            if hi <= lo or ctx.is_cancelled():
                continue
            result = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-ss",
                    str(lo - part["start"]),
                    "-i",
                    part["path"],
                    "-t",
                    str(hi - lo),
                    "-vn",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-f",
                    "s16le",
                    "pipe:1",
                ],
                capture_output=True,
                check=True,
            )
            records.extend(self._transcribe(ctx, result.stdout, lo, 16000))
        self._write(ctx, f"stt/{ctx.step_id}.jsonl", records)

    def _write(self, ctx: StepContext, name: str, records: list[dict]) -> None:
        path = ctx.workspace.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._ctx.events.emit("stt.updated", class_id=ctx.class_id)

    def run_stt_live(self, ctx: StepContext) -> None:
        channel = ctx.channel.channel("audio")
        while not ctx.is_cancelled():
            item = channel.get(ctx.cancel_event)
            if item is EOF:
                return
            records = self._transcribe(
                ctx, item["pcm"], item["start"], item["sample_rate"]
            )
            self._write(ctx, TRANSCRIPT_LOG, records)
            ctx.workspace.commit((TRANSCRIPT_LOG,))

    def get_feed(self, class_id: str) -> dict[str, Any]:
        workspace = PhaseWorkspace(self._ctx.data_dir, class_id, "prepare")
        records = read_log(workspace.resolve(TRANSCRIPT_LOG))
        if not records:
            for name in workspace.list_files():
                if name.startswith("stt/") and name.endswith(".jsonl"):
                    records.extend(read_log(workspace.resolve(name)))
        records.sort(key=lambda item: float(item.get("start") or 0))
        return {"class_id": class_id, "entries": records, "items": records}


__all__ = ["STTPlugin"]
