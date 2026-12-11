from __future__ import annotations

import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from enum import StrEnum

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
from integrations.sjtu_canvas import InputError

from .catalog import Catalog
from .download import MediaDownloader
from .sources import FFmpegSource, SourceSpec
from .tree import build_tree


class StreamView(StrEnum):
    MAIN = "main"
    SCREEN = "screen"


def intervals(duration, seconds):
    return [
        (index * seconds, min(duration, (index + 1) * seconds))
        for index in range(math.ceil(duration / seconds))
    ]


def overlaps(left, right):
    return left[0] < right[1] and right[0] < left[1]


class InputService:
    def __init__(self, plugin: InputPlugin) -> None:
        self._plugin = plugin

    def get_tree(self):
        return self._plugin.get_tree()

    def get_classes(self):
        return self._plugin.get_classes()

    def refresh_tree(self):
        return self._plugin.refresh_tree()

    def get_course_classes(self, course_id):
        return self._plugin.get_course_classes(course_id)

    def start_class(self, class_id: str, auto_note: bool = True):
        return self._plugin.start_class(class_id, auto_note)

    def create_manual(self, title, source, kind="recording", auto_note=True):
        return self._plugin.create_manual(title, source, kind, auto_note)

    def get_class(self, class_id, resolve_media=True):
        return self._plugin.get_class(class_id, resolve_media=resolve_media)


class InputPlugin(Plugin):
    id = "input"
    requires = ("settings",)
    optional_requires = ("stt", "vlm", "notes", "telemetry")
    provides = ("input",)

    def setup(self, ctx: PluginContext) -> None:
        self._ctx = ctx
        self._settings = ctx.require("settings")
        self._lock = threading.RLock()
        self._directory_lock = threading.Lock()
        self._course_locks: dict[str, threading.Lock] = {}
        self._courses: dict[str, dict] = {}
        self._tree: list[dict] = []
        self._tree_loaded = False
        self._tree_errors: list[str] = []
        self._classes: dict[str, dict] = {}
        self._sources: list[FFmpegSource] = []
        self._closed = False
        for spec in _INPUT_SETTINGS:
            self._settings.register(spec)
        self._catalog = Catalog(settings=self._settings)
        ctx.scheduler.register_pool(self.id, "download", "下载录像", default_limit=64)
        ctx.scheduler.register_pool(self.id, "ffmpeg", "媒体处理", default_limit=16)
        ctx.scheduler.register_phase_factory(
            "prepare",
            self._restore_phase,
            prepare=self._prepare_phase,
            on_initialized=self._initialized_phase,
        )
        ctx.events.on("settings.changed", self._settings_changed)
        ctx.register_service("input", InputService(self))

    def teardown(self) -> None:
        with self._lock:
            self._closed = True
            sources = tuple(self._sources)
        for source in sources:
            source.stop()
        self._catalog.close()

    def _settings_changed(self, event):
        if event.get("key") in {"input.canvas_token", "input.canvas_base_url"}:
            with self._directory_lock:
                self._catalog.reset()
                with self._lock:
                    self._tree_loaded = False
                    self._tree = [{**node, "loaded": False} for node in self._tree]

    def _prepare_phase(self, record, ctx):
        ctx.set_stage("resolve")
        meta = record.meta
        if (
            not meta.get("sources")
            and not meta.get("videos")
            and not meta.get("live_id")
        ):
            meta = {**self._class_metadata(record.class_id), **meta}
            record.meta = meta
        resolved = self._resolve_media(dict(meta), ctx)
        meta.update(resolved)
        if ctx.is_cancelled():
            return
        if not meta.get("sources") or not all(meta["sources"]):
            raise ValueError("No media source is available")
        if meta["mode"] != "live":
            ctx.set_stage("probe")
            self._recording_metadata(meta, ctx)
        if ctx.is_cancelled():
            return
        ctx.set_stage("materialize")
        root = self._ctx.class_dir(record.class_id)
        (root / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )

    def _initialized_phase(self, record):
        if (
            record.meta.get("auto_note", True)
            and self._ctx.service("notes") is not None
        ):
            self._ctx.require("notes").generate(record.class_id)

    def _restore_phase(self, record):
        stt = self._ctx.require("stt") if "stt" in record.meta["services"] else None
        vlm = self._ctx.require("vlm") if "vlm" in record.meta["services"] else None
        return (
            self._live_groups
            if record.meta["mode"] == "live"
            else self._recording_groups
        )(record.meta, stt, vlm)

    def get_tree(self):
        self._load_directory()
        return self._tree_response()

    def _tree_response(self, nodes=None, errors=None):
        with self._lock:
            tree = list(self._tree) if nodes is None else nodes
            errors = list(self._tree_errors) if errors is None else errors
        return {"tree": tree, "classes": self.get_classes(), "errors": errors}

    def get_classes(self):
        with self._lock:
            classes = dict(self._classes)
        for path in sorted((self._ctx.data_dir / "classes").glob("*/meta.json")):
            item = json.loads(path.read_text("utf-8"))
            classes[item["class_id"]] = item
        return [
            {"class_id": class_id, "title": item.get("title", "")}
            for class_id, item in classes.items()
        ]

    def refresh_tree(self):
        self._load_directory(refresh=True)
        return self._tree_response()

    def _load_directory(self, *, refresh=False):
        with self._directory_lock:
            with self._lock:
                if self._tree_loaded and not refresh:
                    return
                previous = {node["course_id"]: node for node in self._tree}
                self._tree = [{**node, "loaded": False} for node in self._tree]
            self._catalog.reset()
            try:
                courses = (
                    self._catalog.list_courses() if self._catalog.has_token() else []
                )
            except InputError as exc:
                with self._lock:
                    self._tree_loaded = True
                    self._tree_errors = [str(exc)]
                return
            nodes = build_tree(courses, {})
            for course, node in zip(courses, nodes):
                course_id = str(course["id"])
                node.update(course_id=course_id, loaded=False)
                if course_id in previous:
                    node["children"] = previous[course_id]["children"]
                    node["live"] = previous[course_id].get("live", False)
            with self._lock:
                self._courses = {str(course["id"]): course for course in courses}
                self._tree = nodes
                self._tree_loaded = True
                self._tree_errors = []

    def get_course_classes(self, course_id):
        course_id = str(course_id)
        self._load_directory()
        with self._lock:
            if course_id not in self._courses:
                raise KeyError("Course not found")
            course_lock = self._course_locks.get(course_id)
            if course_lock is None:
                course_lock = threading.Lock()
                self._course_locks[course_id] = course_lock
        with course_lock:
            with self._lock:
                node = next(
                    (n for n in self._tree if n["course_id"] == course_id), None
                )
                if node is None:
                    raise KeyError("Course not found")
                courses = list(self._courses.values())
            if node["loaded"]:
                return self._tree_response([node], [])
            try:
                recordings = self._catalog.list_recordings(course_id)
                date = datetime.now()
                lives = self._catalog.list_lives(
                    (date - timedelta(days=1)).strftime("%Y-%m-%d"),
                    (date + timedelta(days=1)).strftime("%Y-%m-%d"),
                )
            except InputError as exc:
                return self._tree_response([node], [str(exc)])
            loaded = next(
                n
                for n in build_tree(courses, {course_id: recordings}, lives)
                if n["id"] == node["id"]
            )
            loaded.update(course_id=course_id, loaded=True)
            classes = {}
            for child in loaded["children"]:
                value = dict(child["action"]["value"])
                value.update(
                    class_id=child["id"],
                    title=f"{value.get('name', '')} {value.get('label', '')}".strip(),
                    course_id=str(value.get("course") or ""),
                    source_kind=value["kind"],
                )
                classes[child["id"]] = value
            with self._lock:
                for index, current in enumerate(self._tree):
                    if current is node:
                        self._tree[index] = loaded
                        self._classes.update(classes)
                        return self._tree_response([loaded], [])
                    if current["course_id"] == course_id:
                        return self._tree_response([current], [])
            raise KeyError("Course not found")

    def _class_metadata(self, class_id, *, load=True):
        with self._lock:
            meta = self._classes.get(class_id)
        path = self._ctx.data_dir / "classes" / class_id / "meta.json"
        if path.is_file():
            meta = json.loads(path.read_text("utf-8"))
        if meta is None and load:
            self._load_directory()
            course_id = class_id.rsplit("-", 2)[0]
            with self._lock:
                known_course = course_id in self._courses
            if known_course:
                result = self.get_course_classes(course_id)
                if result["errors"]:
                    raise InputError(result["errors"][0])
            with self._lock:
                meta = self._classes.get(class_id)
        if meta is None and not load:
            return {"class_id": class_id}
        if meta is None:
            raise KeyError("Class not found")
        meta = dict(meta)
        meta.pop("course_name", None)
        return meta

    def get_class(self, class_id, *, resolve_media=True):
        meta = self._class_metadata(class_id, load=resolve_media)
        return self._resolve_media(meta) if resolve_media else meta

    def _resolve_media(self, meta, ctx=None):
        class_id = meta["class_id"]
        live = meta.get("kind", meta.get("source_kind")) == SourceKind.LIVE
        meta.setdefault("sources", [])
        if ctx is not None and ctx.is_cancelled():
            return meta
        stream_parts = []
        streams = {}
        if live and meta.get("live_id"):
            devices = self._catalog.get_live_devices(str(meta["live_id"]))
            urls = [str(device["url"]) for device in devices if device.get("url")]
            if urls:
                index = int(self._settings.get("input.live_device"))
                streams["main"] = urls[min(index, len(urls) - 1)]
                if len(urls) > 1:
                    streams["screen"] = urls[1]
                meta["sources"] = [streams["main"]]
                stream_parts = [dict(streams)]
        elif meta.get("videos"):
            resolved = []
            for index, video in enumerate(meta["videos"]):
                if ctx is not None:
                    if ctx.is_cancelled():
                        return meta
                    ctx.report_progress(index, len(meta["videos"]), "sources")
                resolved.append(
                    self._catalog.get_recording_streams(
                        str(meta["course_id"]), str(video)
                    )
                )
            if ctx is not None:
                ctx.report_progress(len(resolved), len(resolved), "sources")
            meta["sources"] = [
                item.get("1") or next(iter(item.values()), "") for item in resolved
            ]
            stream_parts = [
                {
                    "main": item.get("1") or next(iter(item.values()), ""),
                    **({"screen": item["2"]} if item.get("2") else {}),
                }
                for item in resolved
            ]
        elif meta.get("sources"):
            for index, source in enumerate(meta["sources"]):
                main = (
                    source
                    if source.startswith(("http://", "https://"))
                    else f"/api/input/classes/{class_id}/media?part={index}"
                )
                stream_parts.append({"main": main})
        meta["mode"] = "live" if live else "recording"
        meta["stream_parts"] = stream_parts
        return meta

    def start_class(self, class_id: str, auto_note: bool = True):
        meta = self._class_metadata(class_id, load=False)
        meta["auto_note"] = auto_note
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
        with self._lock:
            if self._closed:
                raise RuntimeError("Input service is closed")
        meta["services"] = [
            name
            for name in ("stt", "vlm")
            if self._ctx.service(name) is not None and self._ctx.service(name).enabled()
        ]
        meta["chunks_enabled"] = self._ctx.service("notes") is not None and bool(
            self._settings.get("notes.chunks_enabled")
        )
        if "vlm" in meta["services"]:
            meta["vlm_window_seconds"] = max(
                1.0, float(self._settings.get("vlm.window_seconds"))
            )
        if "stt" in meta["services"]:
            meta["stt_chunk_seconds"] = float(self._settings.get("stt.chunk_seconds"))
        meta["video_fps"] = float(self._settings.get("input.video_fps"))
        record = self._ctx.scheduler.create_phase(
            class_id, "prepare", meta=meta, replace_completed=True
        )
        return {
            "ok": True,
            "class_id": class_id,
            "phase": record.model_dump(),
        }

    def _live_groups(self, meta, stt, vlm):
        def ingest(ctx):
            source = FFmpegSource(
                SourceSpec(meta["sources"][0]),
                ctx,
                audio=stt is not None,
                video=vlm is not None,
                audio_seconds=meta["stt_chunk_seconds"] if stt is not None else 0,
                video_seconds=meta["vlm_window_seconds"] if vlm is not None else 0,
                fps=meta["video_fps"],
                max_frames=int(self._settings.get("vlm.max_frames"))
                if vlm is not None
                else 0,
                fusion=vlm is not None and bool(self._settings.get("vlm.fusion")),
            )
            with self._lock:
                self._sources.append(source)
            try:
                source.run()
            finally:
                with self._lock:
                    self._sources.remove(source)

        steps = [
            StepSpec(
                "ingest",
                ingest,
                writes=("media/live.mkv",),
                quota_fn=lambda ctx: {"download": 1, "ffmpeg": 1},
            )
        ]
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
                    "live_vlm",
                    vlm.run_vlm_live,
                    writes=("visual.jsonl", "vlm/live_vlm"),
                    quota_fn=lambda ctx: {"llm": 1},
                )
            )
        notes = self._ctx.service("notes")
        if notes is not None and meta.get("chunks_enabled", True):
            steps.append(notes.live_step(meta, stt, vlm))
        return [StepGroupSpec("live_stream", tuple(steps))]

    def _recording_path(self, meta, index, url):
        videos = meta.get("videos", [])
        identity = str(videos[index]) if index < len(videos) else url
        return (
            self._ctx.data_dir
            / "classes"
            / meta["class_id"]
            / "phases"
            / "prepare"
            / "media"
            / f"{source_id(identity)}.bin"
        )

    def _recording_metadata(self, meta, ctx):
        parts, position = [], 0.0
        for index, url in enumerate(meta["sources"]):
            if ctx.is_cancelled():
                return
            ctx.report_progress(index, len(meta["sources"]), "sources")
            probe_url = url
            if url.startswith(("http://", "https://")):
                cached = self._recording_path(meta, index, url)
                if cached.is_file():
                    probe_url = str(cached)
            result = ctx.run_process(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration,bit_rate",
                    "-of",
                    "json",
                    probe_url,
                ]
            )
            info = json.loads(result.stdout)["format"]
            duration = float(info["duration"])
            if not math.isfinite(duration) or duration <= 0:
                raise ValueError("The recording duration must be positive")
            parts.append(
                {
                    "url": url,
                    "index": index,
                    "start": position,
                    "end": position + duration,
                    "bit_rate": float(info.get("bit_rate") or 2_000_000),
                }
            )
            position += duration
        ctx.report_progress(len(parts), len(parts), "sources")
        meta["parts"], meta["duration"] = parts, position
        chunks = [("download", "prepare.download_chunk_seconds")]
        chunks.extend(
            (name, f"{name}.chunk_seconds") for name in meta.get("services", [])
        )
        if meta.get("chunks_enabled"):
            chunks.append(("note", "notes.chunk_seconds"))
        for kind, key in chunks:
            seconds = float(self._settings.get(key))
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError(f"{key} must be positive")
            meta[f"{kind}_intervals"] = intervals(position, seconds)
        if meta.get("chunks_enabled"):
            overlap = float(self._settings.get("notes.overlap_seconds"))
            if not math.isfinite(overlap) or overlap < 0:
                raise ValueError("notes.overlap_seconds must not be negative")
            meta["note_intervals"] = [
                {"start": start, "end": end, "context_start": max(0, start - overlap)}
                for start, end in meta["note_intervals"]
            ]

    def _download_lanes(self, estimate):
        pools = {pool["id"]: pool["limit"] for pool in self._ctx.scheduler.list_pools()}
        return max(
            1,
            min(pools["download"], math.ceil(estimate / 32_000_000)),
        )

    def _recording_groups(self, meta, stt, vlm):
        groups, downloads, recognition = [], [], []
        connections = next(
            pool["limit"]
            for pool in self._ctx.scheduler.list_pools()
            if pool["id"] == "download"
        )
        downloader = MediaDownloader(connections=connections)
        download_progress = {}
        progress_lock = threading.Lock()
        last_progress = 0.0
        remote_count = sum(
            part["url"].startswith(("http://", "https://")) for part in meta["parts"]
        )

        def report_download(index, completed, total):
            nonlocal last_progress
            with progress_lock:
                download_progress[index] = (completed, total)
                terminal = len(download_progress) == remote_count and all(
                    total and completed >= total
                    for completed, total in download_progress.values()
                )
                now = time.monotonic()
                if now - last_progress < 0.5 and not terminal:
                    return
                last_progress = now
                progress = {
                    "completed": sum(value[0] for value in download_progress.values()),
                    "unit": "bytes",
                }
                if len(download_progress) == remote_count and all(
                    value[1] for value in download_progress.values()
                ):
                    progress["total"] = sum(
                        value[1] for value in download_progress.values()
                    )
                self._ctx.scheduler.report_phase_progress(
                    meta["class_id"], "prepare", "download", progress
                )

        @contextmanager
        def cache_resource(resources, part):
            path = self._recording_path(meta, part["index"], part["url"])
            handle = downloader.start(
                part["url"],
                path,
                stop_event=resources.cancel_event,
                on_progress=lambda completed, total: report_download(
                    part["index"], completed, total
                ),
            )
            remove_cancel = resources.cancel_event.on_cancel(handle.close)
            try:
                yield handle
                handle.set_prefetch(True)
                result = handle.wait()
                if not result.ok:
                    raise OSError(result.error)
            finally:
                remove_cancel()
                handle.close()

        def cached_source(ctx, part):
            if not part["url"].startswith(("http://", "https://")):
                return part["url"]
            return ctx.resources.acquire(
                ("input.recording", part["index"]),
                lambda: cache_resource(ctx.resources, part),
            ).input_url

        for index, (start, end) in enumerate(meta["download_intervals"]):
            step_id = f"download_{index:04d}"
            sources = [
                part
                for part in meta["parts"]
                if overlaps((start, end), (part["start"], part["end"]))
            ]
            estimate = sum(
                (min(end, part["end"]) - max(start, part["start"]))
                * part["bit_rate"]
                / 8
                for part in sources
            )
            manifest_name = f"chunks/media_{index:04d}.json"
            media_names = tuple(
                f"chunks/media_{index:04d}_{part_index}_{lane}.mp4"
                for part_index in range(len(sources))
                for lane in range(connections)
            )

            def quota(ctx, estimate=estimate):
                lanes = self._download_lanes(estimate)
                return {"download": lanes}

            def download(
                ctx,
                sources=sources,
                start=start,
                end=end,
                index=index,
                manifest_name=manifest_name,
            ):
                lanes = ctx.quota["download"]
                jobs = []
                for part_index, part in enumerate(sources):
                    lo, hi = max(start, part["start"]), min(end, part["end"])
                    for lane in range(lanes):
                        a, b = (
                            lo + (hi - lo) * lane / lanes,
                            lo + (hi - lo) * (lane + 1) / lanes,
                        )
                        name = f"chunks/media_{index:04d}_{part_index}_{lane}.mp4"
                        jobs.append((part, a, b, name))

                def fetch(job):
                    part, a, b, name = job
                    target = ctx.workspace.path(name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    ctx.run_process(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-y",
                            "-copyts",
                            "-start_at_zero",
                            "-ss",
                            str(a - part["start"]),
                            "-i",
                            cached_source(ctx, part),
                            "-to",
                            str(b - part["start"]),
                            "-map",
                            "0:v:0?",
                            "-map",
                            "0:a:0?",
                            "-c",
                            "copy",
                            "-avoid_negative_ts",
                            "disabled",
                            str(target),
                        ]
                    )
                    return {
                        "path": name,
                        "start": a,
                        "end": b,
                        "media_start": a - part["start"],
                    }

                with ThreadPoolExecutor(max_workers=lanes) as pool:
                    parts = list(pool.map(fetch, jobs))
                ctx.workspace.path(manifest_name).write_text(
                    json.dumps({"parts": parts}), encoding="utf-8"
                )

            groups.append(
                StepGroupSpec(
                    step_id,
                    (
                        StepSpec(
                            step_id,
                            download,
                            writes=(manifest_name, *media_names),
                            quota_fn=quota,
                            meta={"start": start, "end": end},
                        ),
                    ),
                )
            )
            downloads.append((step_id, (start, end), manifest_name, media_names))

        for kind, service in (("stt", stt), ("vlm", vlm)):
            if service is None or kind not in meta["services"]:
                continue
            for index, (start, end) in enumerate(meta[f"{kind}_intervals"]):
                step_id = f"{kind}_{index:04d}"
                inputs = [item for item in downloads if overlaps((start, end), item[1])]
                reads = tuple(
                    FileSpec(phase="prepare", path=name)
                    for item in inputs
                    for name in (item[2], *item[3])
                )
                runner = (
                    service.run_stt_chunk if kind == "stt" else service.run_vlm_chunk
                )
                dependencies = tuple(item[0] for item in inputs)
                audio_name = f"audio/{step_id}.pcm"

                def recognition_quota(ctx, kind=kind, start=start, end=end):
                    if kind == "stt":
                        return {"stt": 1}
                    limit = next(
                        pool["limit"]
                        for pool in self._ctx.scheduler.list_pools()
                        if pool["id"] == "llm"
                    )
                    return {
                        "llm": min(
                            8,
                            limit,
                            math.ceil((end - start) / meta["vlm_window_seconds"]),
                        ),
                    }

                if kind == "stt":
                    decode_id = f"audio_{index:04d}"

                    def decode_audio(
                        ctx, inputs=inputs, start=start, end=end, name=audio_name
                    ):
                        from .sources import read_audio

                        target = ctx.workspace.path(name)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        completed = 0.0
                        ctx.report_progress(0, end - start, "seconds")
                        with target.open("wb") as output:
                            for item in inputs:
                                parts = json.loads(
                                    ctx.workspace.path(item[2]).read_text("utf-8")
                                )["parts"]
                                for part in sorted(
                                    parts, key=lambda part: part["start"]
                                ):
                                    lo, hi = (
                                        max(start, part["start"]),
                                        min(end, part["end"]),
                                    )
                                    if hi <= lo or ctx.is_cancelled():
                                        continue
                                    for block in read_audio(
                                        str(ctx.workspace.path(part["path"])),
                                        part["media_start"] + lo - part["start"],
                                        hi - lo,
                                        ctx=ctx,
                                    ):
                                        output.write(block)
                                        completed += len(block) / 32000
                                        ctx.report_progress(
                                            completed, end - start, "seconds"
                                        )

                    groups.append(
                        StepGroupSpec(
                            decode_id,
                            (
                                StepSpec(
                                    decode_id,
                                    decode_audio,
                                    reads=reads,
                                    writes=(audio_name,),
                                    quota_fn=lambda ctx: {"ffmpeg": 1},
                                    meta={"start": start, "end": end},
                                ),
                            ),
                            depends_on=dependencies,
                        )
                    )
                    reads = (FileSpec(phase="prepare", path=audio_name),)
                    dependencies = (decode_id,)

                    def recognize(ctx, start=start, end=end, runner=runner):
                        runner(ctx, start, end)
                else:
                    decode_id = f"video_{index:04d}"
                    image_dir = f"vlm/{step_id}"
                    manifest_name = f"video/{step_id}.json"

                    def prepare_video(
                        ctx,
                        inputs=inputs,
                        start=start,
                        end=end,
                        prepare=service.prepare_vlm_chunk,
                    ):
                        parts = []
                        for item in inputs:
                            for part in json.loads(
                                ctx.workspace.path(item[2]).read_text("utf-8")
                            )["parts"]:
                                parts.append(
                                    {
                                        **part,
                                        "path": str(ctx.workspace.path(part["path"])),
                                    }
                                )
                        ctx.workspace.path("media.json").write_text(
                            json.dumps(
                                {
                                    "parts": parts,
                                    "window_seconds": meta["vlm_window_seconds"],
                                }
                            ),
                            encoding="utf-8",
                        )
                        prepare(ctx, start, end)

                    groups.append(
                        StepGroupSpec(
                            decode_id,
                            (
                                StepSpec(
                                    decode_id,
                                    prepare_video,
                                    reads=reads,
                                    writes=(manifest_name, image_dir),
                                    quota_fn=lambda ctx: {"ffmpeg": 1},
                                    meta={"start": start, "end": end},
                                ),
                            ),
                            depends_on=dependencies,
                        )
                    )
                    reads = tuple(
                        FileSpec(phase="prepare", path=name)
                        for name in (manifest_name, image_dir)
                    )
                    dependencies = (decode_id,)

                    def recognize(ctx, start=start, end=end, runner=runner):
                        runner(ctx, start, end)

                writes = (f"{kind}/{step_id}.jsonl",)
                groups.append(
                    StepGroupSpec(
                        step_id,
                        (
                            StepSpec(
                                step_id,
                                recognize,
                                reads=reads,
                                writes=writes,
                                quota_fn=recognition_quota,
                                meta={"start": start, "end": end},
                            ),
                        ),
                        depends_on=dependencies,
                    )
                )
                recognition.append((step_id, (start, end), writes[0]))

        notes = self._ctx.service("notes")
        if notes is not None and meta.get("chunks_enabled", True):
            for index, interval in enumerate(meta["note_intervals"]):
                inputs = [
                    item
                    for item in recognition
                    if overlaps((interval["context_start"], interval["end"]), item[1])
                ]
                groups.append(
                    notes.chunk_group(
                        index,
                        interval["start"],
                        interval["end"],
                        interval["context_start"],
                        tuple(
                            FileSpec(phase="prepare", path=item[2]) for item in inputs
                        ),
                        tuple(item[0] for item in inputs),
                    )
                )

        def merge(ctx):
            for kind, filename in (
                ("stt", "transcript.jsonl"),
                ("vlm", "visual.jsonl"),
            ):
                records = [
                    record
                    for item in recognition
                    if item[0].startswith(kind + "_")
                    for record in read_log(ctx.workspace.path(item[2]))
                ]
                records.sort(key=lambda item: float(item.get("start") or 0))
                if kind == "vlm" and vlm is not None:
                    records = vlm.merge_records(records)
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
                            FileSpec(phase="prepare", path=item[2])
                            for item in recognition
                        ),
                        writes=("transcript.jsonl", "visual.jsonl"),
                    ),
                ),
                depends_on=tuple(item[0] for item in recognition)
                or tuple(item[0] for item in downloads),
            )
        )
        # Release early recognition work before later downloads consume its slots.
        return sorted(
            groups,
            key=lambda group: max(
                (step.meta.get("end", math.inf) for step in group.steps),
                default=math.inf,
            ),
        )


_INPUT_SETTINGS = [
    SettingsSpec(
        key="prepare.download_chunk_seconds",
        label="下载分片时长（秒）",
        type=SettingType.INT,
        default=120,
        group="媒体处理",
    ),
    SettingsSpec(
        key="input.canvas_token",
        label="访问令牌",
        type=SettingType.STRING,
        default="",
        group="Canvas",
        env=("CANVAS_TOKEN",),
        order=10,
    ),
    SettingsSpec(
        key="input.canvas_base_url",
        label="Canvas 地址",
        type=SettingType.STRING,
        default="https://oc.sjtu.edu.cn",
        group="Canvas",
        env=("CANVAS_BASE_URL",),
        order=0,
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
