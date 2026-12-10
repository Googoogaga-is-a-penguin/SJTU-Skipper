from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

from core.class_material import read_log
from core.lecture import source_id
from core.media import SourceKind
from core.plugin import Plugin, PluginContext
from core.scheduler import (
    FileSpec,
    StepGroupSpec,
    StepSpec,
)
from core.settings_spec import SettingsSpec, SettingType

from .catalog import Catalog
from .download import MediaDownloader
from .ffmpeg import probe_duration
from .sources import FFmpegSource, SourceSpec
from .tree import build_tree


class StreamView(StrEnum):
    MAIN = "main"
    SCREEN = "screen"


class InputService:
    def __init__(self, plugin: InputPlugin) -> None:
        self._plugin = plugin

    def get_tree(self):
        return self._plugin.get_tree()

    def refresh_tree(self):
        return self._plugin.refresh_tree()

    def start_class(self, class_id, mode="full"):
        return self._plugin.start_class(class_id, mode)

    def create_manual(self, title, source, kind="recording", auto_note=True):
        return self._plugin.create_manual(title, source, kind, auto_note)


class InputPlugin(Plugin):
    id = "input"
    requires = ("settings",)
    optional_requires = ("stt", "vlm", "notes", "telemetry")
    provides = ("input",)

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._settings = ctx.require("settings")
        self._lock = threading.RLock()
        self._tree: list[dict] = []
        self._classes: dict[str, dict] = {}
        self._sources: list[FFmpegSource] = []
        self._closed = False
        for spec in _INPUT_SETTINGS:
            self._settings.register(spec)
        self._catalog = Catalog(settings=self._settings)
        ctx.scheduler.register_pool(self.id, "download", "下载录像", default_limit=4)
        ctx.register_service("input", InputService(self))

    def teardown(self) -> None:
        with self._lock:
            self._closed = True
            sources = tuple(self._sources)
        for source in sources:
            source.stop()
        self._catalog.close()

    def get_tree(self):
        with self._lock:
            nodes = list(self._tree)
            classes = list(self._classes.values())
        saved = []
        for path in sorted((self._ctx.data_dir / "classes").glob("*/meta.json")):
            saved.append(json.loads(path.read_text("utf-8")))
        known = {item["class_id"] for item in classes}
        classes.extend(item for item in saved if item["class_id"] not in known)
        return {"tree": nodes, "classes": classes}

    def refresh_tree(self):
        if not self._catalog.has_token():
            return self.get_tree()
        courses = self._catalog.list_courses()
        with ThreadPoolExecutor(max_workers=8) as pool:
            recordings = dict(
                zip(
                    (str(c["id"]) for c in courses),
                    pool.map(
                        lambda c: self._catalog.list_recordings(str(c["id"])), courses
                    ),
                )
            )
        date = datetime.now()
        lives = self._catalog.list_lives(
            (date - timedelta(days=1)).strftime("%Y-%m-%d"),
            (date + timedelta(days=1)).strftime("%Y-%m-%d"),
        )
        nodes = build_tree(courses, recordings, lives)
        classes = {}
        for course in nodes:
            for child in course.get("children", []):
                value = dict(child["action"]["value"])
                value.update(
                    class_id=child["id"],
                    title=f"{value.get('name', '')} {value.get('label', '')}".strip(),
                    course_id=str(value.get("course") or ""),
                    course_name=str(value.get("name") or ""),
                )
                classes[child["id"]] = value
        with self._lock:
            self._tree = nodes
            self._classes.update(classes)
        return self.get_tree()

    def start_class(self, class_id, mode="full"):
        if mode not in {"prepare", "note", "full"}:
            raise ValueError("Select prepare, note, or full processing")
        if mode == "note":
            notes = self._ctx.require("notes")
            return notes.generate(class_id)
        with self._lock:
            meta = self._classes.get(class_id)
        if meta is None:
            path = self._ctx.class_dir(class_id) / "meta.json"
            if path.is_file():
                meta = json.loads(path.read_text("utf-8"))
            else:
                self.refresh_tree()
                meta = self._classes.get(class_id)
        if meta is None:
            raise KeyError("Class not found")
        meta = dict(meta)
        live = meta.get("kind", meta.get("source_kind")) == SourceKind.LIVE
        if live:
            devices = self._catalog.get_live_devices(str(meta["live_id"]))
            index = int(self._settings.get("input.live_device", "0"))
            urls = [
                str(device.get("url") or "") for device in devices if device.get("url")
            ]
            if not urls:
                raise ValueError("No live media source is available")
            meta["sources"] = [urls[min(index, len(urls) - 1)]]
        elif not meta.get("sources"):
            meta["sources"] = [
                self._catalog.get_recording_url(str(meta["course_id"]), str(video))
                for video in meta.get("videos", [])
            ]
        if not meta.get("sources"):
            raise ValueError("No recording source is available")
        meta["mode"] = "live" if live else "recording"
        meta["auto_note"] = mode == "full"
        return self._schedule(meta)

    def create_manual(self, title, source, kind="recording", auto_note=True):
        kind = SourceKind(kind)
        class_id = source_id(source)
        meta = {
            "class_id": class_id,
            "title": title,
            "source_kind": kind,
            "sources": [source],
            "mode": "live" if kind == SourceKind.LIVE else "recording",
            "auto_note": auto_note,
        }
        with self._lock:
            self._classes[class_id] = meta
        return self._schedule(meta)

    def _schedule(self, meta):
        class_id = meta["class_id"]
        root = self._ctx.class_dir(class_id)
        with self._lock:
            if self._closed:
                raise RuntimeError("Input service is closed")
            existing = next(
                (
                    p
                    for p in self._ctx.scheduler.snapshot().phases
                    if p.class_id == class_id and p.phase == "prepare"
                ),
                None,
            )
            if existing is not None:
                raise RuntimeError("The prepare phase already exists")
            (root / "meta.json").write_text(
                json.dumps(meta, ensure_ascii=False), encoding="utf-8"
            )
            stt, vlm = self._ctx.service("stt"), self._ctx.service("vlm")
            stt = stt if stt is not None and stt.enabled() else None
            vlm = vlm if vlm is not None and vlm.enabled() else None
            groups = (
                self._live_groups(meta, stt, vlm)
                if meta["mode"] == "live"
                else self._recording_groups(meta, stt, vlm)
            )
            record = self._ctx.scheduler.create_phase(
                class_id, "prepare", groups, meta=meta
            )
        return {"ok": True, "class_id": class_id, "phase": record.model_dump()}

    def _live_groups(self, meta, stt, vlm):
        def ingest(ctx):
            source = FFmpegSource(
                SourceSpec(meta["sources"][0], meta["title"]),
                ctx,
                audio=stt is not None,
                video=vlm is not None,
                audio_seconds=float(self._settings.get("stt.chunk_seconds", 30)),
                video_seconds=float(self._settings.get("vlm.chunk_seconds", 300)),
                fps=float(self._settings.get("input.video_fps", 4)),
            )
            with self._lock:
                self._sources.append(source)
            try:
                source.run()
            finally:
                with self._lock:
                    self._sources.remove(source)

        steps = [StepSpec("ingest", ingest)]
        if stt is not None:
            steps.append(
                StepSpec(
                    "stt",
                    stt.run_stt_live,
                    writes=("transcript.jsonl",),
                    quota_fn=lambda ctx: {"stt": 1},
                )
            )
        if vlm is not None:
            steps.append(
                StepSpec(
                    "vlm",
                    vlm.run_vlm_live,
                    writes=("visual.jsonl", "vlm/vlm.jpg"),
                    quota_fn=lambda ctx: {"vlm": 1},
                )
            )
        return (StepGroupSpec("live", tuple(steps)),)

    def _recording_groups(self, meta, stt, vlm):
        groups = []
        part_names = []
        for index, url in enumerate(meta["sources"]):
            name = f"media/part-{index:04d}.json"
            part_names.append(name)

            def download(ctx, index=index, url=url, name=name):
                cache = (
                    self._ctx.class_dir(ctx.class_id) / "media" / f"{index:04d}.media"
                )
                cache.parent.mkdir(parents=True, exist_ok=True)
                if url.startswith(("http://", "https://")):
                    result = MediaDownloader().download(
                        url, cache, stop_event=ctx.cancel_event
                    )
                    if not result.ok:
                        raise OSError(result.error)
                    path = result.path
                else:
                    path = Path(url).expanduser().resolve()
                    if not path.is_file():
                        raise FileNotFoundError(path)
                record = {"path": str(path), "duration": probe_duration(str(path))}
                target = ctx.workspace.path(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(record), encoding="utf-8")

            groups.append(
                StepGroupSpec(
                    f"download-{index}",
                    (
                        StepSpec(
                            f"download-{index}",
                            download,
                            writes=(name,),
                            quota_fn=lambda ctx: {"download": 1},
                        ),
                    ),
                )
            )

        def manifest(ctx):
            parts, position = [], 0.0
            for name in part_names:
                item = json.loads(ctx.workspace.path(name).read_text("utf-8"))
                parts.append(
                    {**item, "start": position, "end": position + item["duration"]}
                )
                position += item["duration"]
            ctx.workspace.path("media.json").write_text(
                json.dumps({"parts": parts, "duration": position}), encoding="utf-8"
            )
            path = self._ctx.class_dir(ctx.class_id) / "meta.json"
            metadata = {**meta, "duration": position}
            path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")

        groups.append(
            StepGroupSpec(
                "manifest",
                (
                    StepSpec(
                        "manifest",
                        manifest,
                        reads=tuple(
                            FileSpec(phase="prepare", path=name) for name in part_names
                        ),
                        writes=("media.json",),
                    ),
                ),
                depends_on=tuple(group.id for group in groups),
            )
        )
        recognition_ids = []
        for index in range(len(part_names)):
            for kind, service in (("stt", stt), ("vlm", vlm)):
                if service is None:
                    continue
                step_id = f"{kind}-{index:04d}"
                recognition_ids.append(step_id)

                def recognize(ctx, index=index, kind=kind, service=service):
                    data = json.loads(
                        ctx.workspace.path("media.json").read_text("utf-8")
                    )
                    part = data["parts"][index]
                    seconds = max(
                        1,
                        float(
                            self._settings.get(
                                f"{kind}.chunk_seconds", 30 if kind == "stt" else 300
                            )
                        ),
                    )
                    position = part["start"]
                    runner = (
                        service.run_stt_chunk
                        if kind == "stt"
                        else service.run_vlm_chunk
                    )
                    while position < part["end"] and not ctx.is_cancelled():
                        end = min(part["end"], position + seconds)
                        runner(ctx, position, end)
                        position = end

                writes = (f"{kind}/{step_id}.jsonl",)
                if kind == "vlm":
                    writes += (f"vlm/{step_id}.jpg",)
                groups.append(
                    StepGroupSpec(
                        step_id,
                        (
                            StepSpec(
                                step_id,
                                recognize,
                                reads=(FileSpec(phase="prepare", path="media.json"),),
                                writes=writes,
                                quota_fn=lambda ctx, kind=kind: {kind: 1},
                            ),
                        ),
                        depends_on=("manifest",),
                    )
                )

        def merge(ctx):
            for kind, filename in (
                ("stt", "transcript.jsonl"),
                ("vlm", "visual.jsonl"),
            ):
                records = []
                for name in recognition_ids:
                    if name.startswith(kind + "-"):
                        records.extend(
                            read_log(ctx.workspace.path(f"{kind}/{name}.jsonl"))
                        )
                records.sort(key=lambda item: float(item.get("start") or 0))
                with ctx.workspace.path(filename).open("w", encoding="utf-8") as handle:
                    for item in records:
                        handle.write(json.dumps(item, ensure_ascii=False) + "\n")
            self._ctx.events.emit("reader.updated", class_id=ctx.class_id)

        groups.append(
            StepGroupSpec(
                "merge",
                (
                    StepSpec(
                        "merge",
                        merge,
                        reads=tuple(
                            FileSpec(
                                phase="prepare",
                                path=f"{name.split('-')[0]}/{name}.jsonl",
                            )
                            for name in recognition_ids
                        ),
                        writes=("transcript.jsonl", "visual.jsonl"),
                    ),
                ),
                depends_on=tuple(recognition_ids) or ("manifest",),
            )
        )
        return groups


_INPUT_SETTINGS = [
    SettingsSpec(
        key="input.canvas_token",
        label="访问令牌",
        type=SettingType.STRING,
        default="",
        group="Canvas",
        secret=True,
        env=("CANVAS_TOKEN",),
    ),
    SettingsSpec(
        key="input.canvas_base_url",
        label="Canvas 地址",
        type=SettingType.STRING,
        default="https://oc.sjtu.edu.cn",
        group="Canvas",
        env=("CANVAS_BASE_URL",),
    ),
    SettingsSpec(
        key="input.video_fps",
        label="视频帧率（帧/秒）",
        type=SettingType.FLOAT,
        default=4.0,
        group="播放",
    ),
    SettingsSpec(
        key="input.live_device",
        label="默认设备索引",
        type=SettingType.SELECT,
        default="0",
        group="直播",
        options=("0", "1", "2", "3"),
    ),
]
