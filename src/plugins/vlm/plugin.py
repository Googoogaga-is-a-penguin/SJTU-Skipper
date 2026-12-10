from __future__ import annotations

import base64
import io
import json
import threading
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from core.agent_types import FinishReason, IpcMethod
from core.class_material import read_log
from core.plugin import Plugin, PluginContext
from core.scheduler import EOF, PhaseWorkspace, StepContext
from core.settings_spec import SettingsSpec, SettingType

from .board import BoardStore
from .fusion import extract_chalk_grid_features, fuse_frames_with_features
from .prompts import (
    BLANK_BOARD_MARKER,
    build_recognition_messages,
    collapse_repetitions,
    deduplicate_transcription,
    is_trivial_board_text,
)

VISUAL_LOG = "visual.jsonl"


@dataclass(frozen=True, slots=True)
class VideoFrame:
    data: bytes
    timestamp: float


class VLMService:
    def __init__(self, plugin: VlmPlugin) -> None:
        self._plugin = plugin

    def enabled(self) -> bool:
        return self._plugin.enabled()

    def run_vlm_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        self._plugin.run_vlm_chunk(ctx, start, end)

    def run_vlm_live(self, ctx: StepContext) -> None:
        self._plugin.run_vlm_live(ctx)

    def get_feed(self, class_id: str) -> dict[str, Any]:
        return self._plugin.get_feed(class_id)


class VlmPlugin(Plugin):
    id = "vlm"
    requires = ("settings", "llm")
    optional_requires = ("telemetry",)
    provides = ("vlm",)

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._llm = ctx.require("llm")
        self._lock = threading.Lock()
        self._requests: set[str] = set()
        self._llm.register_role(
            self.id, "board_recognition", "板书识别", input=("text", "image")
        )
        settings = ctx.require("settings")
        for key, label, kind, default in (
            ("enabled", "启用板书识别", SettingType.BOOL, True),
            ("chunk_seconds", "分片时长（秒）", SettingType.INT, 300),
            ("fps", "采样帧率（帧/秒）", SettingType.FLOAT, 4.0),
            ("window_seconds", "窗口时长（秒）", SettingType.FLOAT, 20.0),
            ("max_frames", "每窗口帧数上限（帧）", SettingType.INT, 12),
            ("fusion", "融合多帧画面", SettingType.BOOL, True),
            ("history_windows", "板书去重窗口数（个）", SettingType.INT, 8),
            ("board_recall_top_k", "板书召回条数", SettingType.INT, 8),
            ("loop_max_attempts", "重复输出尝试上限（次）", SettingType.INT, 3),
        ):
            settings.register(
                SettingsSpec(
                    key=f"vlm.{key}",
                    label=label,
                    type=kind,
                    default=default,
                    group="VLM",
                )
            )
        ctx.scheduler.register_pool(self.id, "vlm", "板书识别", default_limit=8)
        ctx.register_service("vlm", VLMService(self))

    def teardown(self) -> None:
        with self._lock:
            requests = tuple(self._requests)
        for request in requests:
            self._llm.cancel(request)

    def _setting(self, key: str, default: Any = None) -> Any:
        return self._ctx.require("settings").get(key, default)

    def enabled(self) -> bool:
        return bool(self._setting("vlm.enabled", True))

    def _recognize(
        self,
        ctx: StepContext,
        start: float,
        end: float,
        frames: list[VideoFrame],
        board: BoardStore,
    ) -> list[dict]:
        if not frames or ctx.is_cancelled() or not self.enabled():
            return []
        limit = int(self._setting("vlm.max_frames", 12))
        if 0 < limit < len(frames):
            frames = [frames[index * len(frames) // limit] for index in range(limit)]
        if self._setting("vlm.fusion", True) and len(frames) >= 3:
            image, features = fuse_frames_with_features(frames)
        else:
            with Image.open(io.BytesIO(frames[-1].data)) as source:
                image = np.asarray(source.convert("L"), dtype=np.uint8)
            features = extract_chalk_grid_features(image, is_binary_mask=False)
        encoded = io.BytesIO()
        Image.fromarray(image).save(encoded, format="JPEG", quality=92)
        name = f"vlm/{ctx.step_id}.jpg"
        image_path = ctx.workspace.path(name)
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(encoded.getvalue())
        hints = read_log(
            PhaseWorkspace(self._ctx.data_dir, ctx.class_id, "prepare").resolve(
                "transcript.jsonl"
            )
        )
        hint = "\n".join(
            row["text"]
            for row in hints
            if start - 60 <= float(row.get("start") or 0) < start
        )[-500:]
        recalled = board.recall(
            start,
            grid_features=features,
            transcript_hint=hint,
            top_k=max(0, int(self._setting("vlm.board_recall_top_k", 8))),
        )
        request = f"vlm-{ctx.class_id}-{ctx.step_id}"
        with self._lock:
            self._requests.add(request)
        try:
            response = self._llm.call(
                IpcMethod.GENERATE,
                role="board_recognition",
                session_id=request,
                class_id=ctx.class_id,
                temperature=0.1,
                loop_max_attempts=max(
                    1, int(self._setting("vlm.loop_max_attempts", 3))
                ),
                messages=build_recognition_messages(
                    timestamp=f"{start:.3f}s - {end:.3f}s",
                    image_data_url="data:image/jpeg;base64,"
                    + base64.b64encode(encoded.getvalue()).decode(),
                    prior_transcript=hint,
                    recalled_board=recalled,
                ),
            )
        finally:
            with self._lock:
                self._requests.discard(request)
        if ctx.is_cancelled():
            return []
        if response.get("error"):
            raise RuntimeError(str(response["error"]))
        if response.get("finish_reason") == FinishReason.LENGTH:
            raise RuntimeError("VLM output reached the token limit")
        text = collapse_repetitions(str(response.get("content") or "").strip())
        if not text or text == BLANK_BOARD_MARKER or is_trivial_board_text(text):
            return []
        text = deduplicate_transcription(
            text, [row["text"] for row in self.get_feed(ctx.class_id)["entries"]][-8:]
        )
        text = board.deduplicate(
            text,
            recent_window_limit=max(0, int(self._setting("vlm.history_windows", 8))),
            recalled_units=recalled,
        )
        if not text:
            return []
        board.record(start, end, text, grid_features=features)
        return [{"start": start, "end": end, "text": text, "image_path": name}]

    def run_vlm_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        from plugins.input.sources import read_video

        manifest = json.loads(ctx.workspace.path("media.json").read_text("utf-8"))
        frames = []
        window = max(1.0, float(self._setting("vlm.window_seconds", 20)))
        lo, hi = (
            max(start, (start + end - window) / 2),
            min(end, (start + end + window) / 2),
        )
        for part in manifest["parts"]:
            a, b = max(lo, part["start"]), min(hi, part["end"])
            if b > a:
                frames.extend(
                    read_video(
                        part["path"],
                        a - part["start"],
                        b - a,
                        offset=a,
                        fps=float(self._setting("vlm.fps", 4)),
                    )
                )
        board = BoardStore()
        board.load_from_jsonl(
            PhaseWorkspace(self._ctx.data_dir, ctx.class_id, "prepare").resolve(
                VISUAL_LOG
            )
        )
        self._write(
            ctx, f"vlm/{ctx.step_id}.jsonl", self._recognize(ctx, lo, hi, frames, board)
        )

    def _write(self, ctx: StepContext, name: str, records: list[dict]) -> None:
        path = ctx.workspace.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._ctx.events.emit("vlm.updated", class_id=ctx.class_id)

    def run_vlm_live(self, ctx: StepContext) -> None:
        channel = ctx.channel.channel("video")
        board = BoardStore()
        while not ctx.is_cancelled():
            item = channel.get(ctx.cancel_event)
            if item is EOF:
                return
            frames = [VideoFrame(data, stamp) for stamp, data in item["frames"]]
            records = self._recognize(ctx, item["start"], item["end"], frames, board)
            self._write(ctx, VISUAL_LOG, records)
            ctx.workspace.commit((VISUAL_LOG,))

    def get_feed(self, class_id: str) -> dict[str, Any]:
        workspace = PhaseWorkspace(self._ctx.data_dir, class_id, "prepare")
        records = read_log(workspace.resolve(VISUAL_LOG))
        if not records:
            for name in workspace.list_files():
                if name.startswith("vlm/") and name.endswith(".jsonl"):
                    records.extend(read_log(workspace.resolve(name)))
        records.sort(key=lambda item: float(item.get("start") or 0))
        return {"class_id": class_id, "entries": records, "items": records}


VLMPlugin = VlmPlugin
