from __future__ import annotations

import base64
import io
import json
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import numpy as np
from PIL import Image

from core.agent_types import FinishReason, GenerationErrorCode, IPCMethod
from core.class_material import read_log
from core.media import FrameSampler
from core.plugin import Plugin, PluginContext
from core.scheduler import EOF, PhaseWorkspace, StepContext
from core.settings_spec import SettingsSpec, SettingType

from .board import BoardStore
from .fusion import extract_chalk_grid_features, fuse_frames_with_features
from .prompts import (
    build_recognition_messages,
    collapse_repetitions,
    deduplicate_transcription,
    is_trivial_board_text,
)


@dataclass(frozen=True, slots=True)
class VideoFrame:
    data: np.ndarray
    timestamp: float


class VLMService:
    def __init__(self, plugin: VLMPlugin) -> None:
        self._plugin = plugin

    def enabled(self) -> bool:
        return self._plugin.enabled()

    def prepare_vlm_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        self._plugin.prepare_vlm_chunk(ctx, start, end)

    def run_vlm_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        self._plugin.run_vlm_chunk(ctx, start, end)

    def run_vlm_live(self, ctx: StepContext) -> None:
        self._plugin.run_vlm_live(ctx)

    def get_feed(self, class_id: str) -> dict[str, Any]:
        return self._plugin.get_feed(class_id)

    def merge_records(self, records: list[dict]) -> list[dict]:
        return self._plugin.merge_records(records)


class VLMPlugin(Plugin):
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
        for spec in _VLM_SETTINGS:
            settings.register(spec)
        ctx.register_service("vlm", VLMService(self))

    def teardown(self) -> None:
        with self._lock:
            requests = tuple(self._requests)
        for request in requests:
            self._llm.cancel(request)

    def _setting(self, key: str) -> Any:
        return self._ctx.require("settings").get(key)

    def enabled(self) -> bool:
        return bool(self._setting("vlm.enabled"))

    def _prepare(self, ctx, frames, name):
        if self._setting("vlm.fusion") and len(frames) >= 3:
            image, features = fuse_frames_with_features(frames)
        else:
            image = frames[-1].data
            features = extract_chalk_grid_features(image, is_binary_mask=False)
        encoded = io.BytesIO()
        Image.fromarray(image).save(encoded, format="JPEG", quality=92)
        data = encoded.getvalue()
        image_path = ctx.workspace.path(name)
        image_path.parent.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(data)
        return data, features, name

    def _request(self, ctx, start, end, prepared, board):
        data, features, name = prepared
        if ctx.is_cancelled():
            return None
        workspace = PhaseWorkspace(self._ctx.data_dir, ctx.class_id, "prepare")
        hints = read_log(workspace.resolve("transcript.jsonl"))
        if not hints:
            for filename in workspace.resolve("stt").glob("*.jsonl"):
                hints.extend(read_log(filename))
        hints.sort(key=lambda row: float(row.get("start") or 0))
        hint = "\n".join(
            row["text"]
            for row in hints
            if start - 60 <= float(row.get("start") or 0) < start
        )[-500:]
        history = max(0, int(self._setting("vlm.history_windows")))
        recalled = (
            board.recall(
                start,
                grid_features=features,
                transcript_hint=hint,
                top_k=max(0, int(self._setting("vlm.board_recall_top_k"))),
            )
            if history
            else []
        )
        request = f"vlm-{uuid4().hex}-{round(start * 1_000_000_000)}"
        with self._lock:
            self._requests.add(request)
        remove_cancel = ctx.on_cancel(lambda: self._llm.cancel(request))
        try:
            response = self._llm.call(
                IPCMethod.GENERATE,
                role="board_recognition",
                session_id=request,
                class_id=ctx.class_id,
                temperature=0.1,
                messages=build_recognition_messages(
                    timestamp=f"{start:.3f}s - {end:.3f}s",
                    image_data_url="data:image/jpeg;base64,"
                    + base64.b64encode(data).decode(),
                    prior_transcript=hint,
                    recalled_board=recalled,
                ),
            )
        finally:
            remove_cancel()
            with self._lock:
                self._requests.discard(request)
        if ctx.is_cancelled():
            return None
        if error := response.get("error"):
            if (
                isinstance(error, dict)
                and error.get("code") == GenerationErrorCode.THINKING_LOOP
            ):
                return None
            raise RuntimeError(str(error))
        if response.get("finish_reason") == FinishReason.LENGTH:
            raise RuntimeError("VLM output reached the token limit")
        return {
            "text": str(response.get("content") or "").strip(),
            "features": features,
            "recalled": recalled,
            "image_path": name,
        }

    def _commit(self, start, end, result, board):
        if result is None:
            return []
        text = collapse_repetitions(result["text"])
        if not text or text == "【黑板暂无板书】" or is_trivial_board_text(text):
            return []
        history = max(0, int(self._setting("vlm.history_windows")))
        if history:
            text = deduplicate_transcription(
                text, [entry.text for entry in board.entries()[-history:]]
            )
        text = board.deduplicate(
            text, recent_window_limit=history, recalled_units=result["recalled"]
        )
        if not text:
            return []
        board.record(start, end, text, grid_features=result["features"])
        return [
            {
                "start": start,
                "end": end,
                "text": text,
                "image_path": result["image_path"],
            }
        ]

    def _recognize(self, ctx, start, end, frames, board, image_name=None) -> list[dict]:
        if not frames or ctx.is_cancelled() or not self.enabled():
            return []
        prepared = self._prepare(ctx, frames, image_name or f"vlm/{ctx.step_id}.jpg")
        result = self._request(ctx, start, end, prepared, board)
        return self._commit(start, end, result, board)

    def _windows(self, ctx, manifest, start, end):
        from plugins.input.sources import read_video

        window = max(1.0, float(manifest["window_seconds"]))
        lo, hi = start, min(end, start + window)
        limit = int(self._setting("vlm.max_frames"))
        last_only = not self._setting("vlm.fusion") or limit in (1, 2)
        samples = FrameSampler(lo, hi, limit, last_only=last_only)
        for part in sorted(manifest["parts"], key=lambda item: item["start"]):
            a, b = max(start, part["start"]), min(end, part["end"])
            if b <= a or ctx.is_cancelled():
                continue
            with closing(
                read_video(
                    part["path"],
                    part["media_start"] + a - part["start"],
                    b - a,
                    offset=a,
                    fps=float(self._setting("vlm.fps")),
                    ctx=ctx,
                )
            ) as decoded:
                for frame in decoded:
                    while frame.timestamp >= hi and lo < end:
                        yield (
                            lo,
                            hi,
                            [VideoFrame(data, stamp) for stamp, data in samples.frames],
                        )
                        lo, hi = hi, min(end, hi + window)
                        samples = FrameSampler(lo, hi, limit, last_only=last_only)
                    if frame.timestamp < end:
                        samples.add(frame.timestamp, frame.data)
        while lo < end and not ctx.is_cancelled():
            yield lo, hi, [VideoFrame(data, stamp) for stamp, data in samples.frames]
            lo, hi = hi, min(end, hi + window)
            samples = FrameSampler(lo, hi, limit, last_only=last_only)

    def _concurrency(self, ctx):
        return max(1, min(8, ctx.quota.get("llm", 1)))

    def prepare_vlm_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        manifest = json.loads(ctx.workspace.path("media.json").read_text("utf-8"))
        step_id = ctx.step_id.replace("video_", "vlm_", 1)
        windows = []
        ctx.report_progress(0, end - start, "seconds")
        with closing(self._windows(ctx, manifest, start, end)) as decoded:
            for index, (lo, hi, frames) in enumerate(decoded):
                if ctx.is_cancelled():
                    return
                prepared = bool(frames) and self.enabled()
                if prepared:
                    image_path = f"vlm/{step_id}/{index:04d}.jpg"
                    _, features, _ = self._prepare(ctx, frames, image_path)
                    frames.clear()
                    features_path = image_path.removesuffix(".jpg") + ".npy"
                    np.save(
                        ctx.workspace.path(features_path), features, allow_pickle=False
                    )
                windows.append(prepared)
                ctx.report_progress(hi - start, end - start, "seconds")
        target = ctx.workspace.path(f"video/{step_id}.json")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(
                {
                    "window_seconds": max(1.0, float(manifest["window_seconds"])),
                    "prepared": windows,
                }
            ),
            encoding="utf-8",
        )

    def run_vlm_chunk(self, ctx: StepContext, start: float, end: float) -> None:
        manifest = json.loads(
            ctx.workspace.path(f"video/{ctx.step_id}.json").read_text("utf-8")
        )
        window_seconds = manifest["window_seconds"]
        concurrency = self._concurrency(ctx)
        board = BoardStore()
        records = []
        pending = deque()
        completed = 0.0
        duration = end - start
        ctx.report_progress(0, duration, "seconds")

        def progress(seconds):
            nonlocal completed
            if not ctx.is_cancelled():
                completed += seconds
                ctx.report_progress(completed, duration, "seconds")

        def drain():
            lo, hi, future = pending.popleft()
            records.extend(self._commit(lo, hi, future.result(), board))
            progress(hi - lo)

        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            try:
                for index, available in enumerate(manifest["prepared"]):
                    lo = start + index * window_seconds
                    hi = min(end, lo + window_seconds)
                    if ctx.is_cancelled():
                        break
                    if len(pending) >= concurrency:
                        drain()
                    if not available or not self.enabled():
                        progress(hi - lo)
                        continue
                    name = f"vlm/{ctx.step_id}/{index:04d}.jpg"
                    features = np.load(
                        ctx.workspace.path(f"vlm/{ctx.step_id}/{index:04d}.npy"),
                        allow_pickle=False,
                    )
                    prepared = ctx.workspace.path(name).read_bytes(), features, name
                    pending.append(
                        (
                            lo,
                            hi,
                            pool.submit(self._request, ctx, lo, hi, prepared, board),
                        )
                    )
                while pending and not ctx.is_cancelled():
                    drain()
            except Exception:
                ctx.cancel_event.set()
                raise
            finally:
                for _, _, future in pending:
                    future.cancel()
        self._write(ctx, f"vlm/{ctx.step_id}.jsonl", records)

    def merge_records(self, records: list[dict]) -> list[dict]:
        board = BoardStore()
        merged = []
        for row in sorted(records, key=lambda item: float(item["start"])):
            result = {
                "text": row["text"],
                "features": None,
                "recalled": (),
                "image_path": row["image_path"],
            }
            merged.extend(self._commit(row["start"], row["end"], result, board))
        return merged

    def _write(
        self, ctx: StepContext, name: str, records: list[dict], *, notify=True
    ) -> None:
        path = ctx.workspace.path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        if notify:
            self._ctx.events.emit("vlm.updated", class_id=ctx.class_id)

    def run_vlm_live(self, ctx: StepContext) -> None:
        ctx.workspace.path("visual.jsonl").write_text("", encoding="utf-8")
        channel = ctx.channel.channel("video", maxsize=2)
        board = BoardStore()
        index = 0
        end = 0.0
        ctx.report_progress(0, 0, "seconds")
        while not ctx.is_cancelled():
            item = channel.get(ctx.cancel_event)
            if item is EOF:
                break
            ctx.report_progress(end, item["end"], "seconds")
            frames = [VideoFrame(data, stamp) for stamp, data in item["frames"]]
            name = f"vlm/{ctx.step_id}/{index:08d}.jpg"
            records = self._recognize(
                ctx, item["start"], item["end"], frames, board, image_name=name
            )
            if ctx.is_cancelled():
                return
            self._write(ctx, "visual.jsonl", records, notify=False)
            ctx.workspace.commit(("visual.jsonl", name))
            end = item["end"]
            ctx.report_progress(end, end, "seconds")
            self._ctx.events.emit(
                "vlm.updated", class_id=ctx.class_id, end=end, final=False
            )
            index += 1
        if not ctx.is_cancelled():
            ctx.workspace.commit(("visual.jsonl",))
            self._ctx.events.emit(
                "vlm.updated", class_id=ctx.class_id, end=end, final=True
            )

    def get_feed(self, class_id: str) -> dict[str, Any]:
        workspace = PhaseWorkspace(self._ctx.data_dir, class_id, "prepare")
        records = read_log(workspace.resolve("visual.jsonl"))
        if not records:
            for name in workspace.list_files():
                if name.startswith("vlm/") and name.endswith(".jsonl"):
                    records.extend(read_log(workspace.resolve(name)))
        records.sort(key=lambda item: float(item.get("start") or 0))
        return {"class_id": class_id, "entries": records, "items": records}


_VLM_SETTINGS = (
    SettingsSpec(
        key="vlm.enabled",
        label="启用板书识别",
        type=SettingType.BOOL,
        default=True,
        group="VLM",
        order=0,
    ),
    SettingsSpec(
        key="vlm.chunk_seconds",
        label="分片时长（秒）",
        type=SettingType.INT,
        default=300,
        group="VLM",
        section="识别窗口",
        order=10,
    ),
    SettingsSpec(
        key="vlm.fps",
        label="采样帧率（帧/秒）",
        type=SettingType.FLOAT,
        default=4.0,
        group="VLM",
        section="识别窗口",
        order=20,
    ),
    SettingsSpec(
        key="vlm.window_seconds",
        label="窗口时长（秒）",
        type=SettingType.FLOAT,
        default=20.0,
        group="VLM",
        section="识别窗口",
        order=30,
    ),
    SettingsSpec(
        key="vlm.fusion",
        label="融合多帧画面",
        type=SettingType.BOOL,
        default=True,
        group="VLM",
        section="识别窗口",
        order=40,
    ),
    SettingsSpec(
        key="vlm.max_frames",
        label="每窗口帧数上限（帧）",
        type=SettingType.INT,
        default=12,
        group="VLM",
        section="识别限制",
        order=100,
    ),
    SettingsSpec(
        key="vlm.history_windows",
        label="板书去重窗口数（个）",
        type=SettingType.INT,
        default=8,
        group="VLM",
        section="识别限制",
        order=110,
    ),
    SettingsSpec(
        key="vlm.board_recall_top_k",
        label="板书召回条数",
        type=SettingType.INT,
        default=8,
        group="VLM",
        section="识别限制",
        order=120,
    ),
)
