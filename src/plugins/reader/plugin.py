"""Read published notes, completed chunks, and active drafts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.file_access import path_lock, publication_lock
from core.plugin import Plugin, PluginContext
from core.scheduler.models import PhaseRecord
from core.scheduler.workspace import normalize_rel_path


class ReaderService:
    """Expose class documents and their content."""

    __slots__ = ("_plugin",)

    def __init__(self, plugin: ReaderPlugin) -> None:
        self._plugin = plugin

    def list_documents(self, class_id: str) -> dict[str, list[dict[str, Any]]]:
        return self._plugin.list_documents(class_id)

    def get_content(
        self,
        class_id: str,
        source_kind: str,
        phase: str,
        path: str,
        *,
        step_id: str | None = None,
    ) -> dict[str, Any]:
        return self._plugin.get_content(
            class_id, source_kind, phase, path, step_id=step_id
        )


class ReaderPlugin(Plugin):
    id = "reader"
    requires: tuple[str, ...] = ()
    provides = ("reader",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx

        ctx.register_service("reader", ReaderService(self))

    def list_documents(self, class_id: str) -> dict[str, list[dict[str, Any]]]:
        class_id = normalize_rel_path(class_id)
        result: dict[str, list[dict[str, Any]]] = {
            "published": [],
            "chunks": [],
            "drafts": [],
        }
        phases = {
            phase.phase: phase
            for phase in self.ctx.scheduler.snapshot().phases
            if phase.class_id == class_id
        }
        root = self.ctx.data_dir / "classes" / class_id / "phases"
        for phase_root in sorted(root.iterdir()) if root.is_dir() else []:
            if not phase_root.is_dir():
                continue
            for path in sorted(phase_root.rglob("*.md")):
                relative = path.relative_to(phase_root).as_posix()
                if not path.name.startswith(("note_", "chunk_note_")):
                    continue
                kind = (
                    "chunk"
                    if relative.startswith("chunks/")
                    or path.stem.startswith("chunk_note_")
                    else "published"
                )
                item = self._document_item(relative, phase_root.name, kind)
                if kind == "chunk":
                    self._document_timing(item, path, phases.get(phase_root.name))
                result["chunks" if kind == "chunk" else "published"].append(item)
        drafts = self.ctx.data_dir / "tmp" / class_id
        for phase_root in sorted(drafts.iterdir()) if drafts.is_dir() else []:
            if not phase_root.is_dir():
                continue
            for step_root in sorted(phase_root.iterdir()):
                if not step_root.is_dir():
                    continue
                for path in sorted(step_root.rglob("*.md")):
                    relative = path.relative_to(step_root).as_posix()
                    if not path.name.startswith(("note_", "chunk_note_")):
                        continue
                    if relative.startswith("_deps/"):
                        continue
                    item = self._document_item(relative, phase_root.name, "draft")
                    if (
                        relative.startswith("chunks/")
                        and (root / phase_root.name / relative).is_file()
                    ):
                        continue
                    item["step_id"] = step_root.name.rsplit("-", 1)[0]
                    item["path"] = f"{step_root.name}/{relative}"
                    item["key"] = f"{phase_root.name}:{item['path']}"
                    self._document_timing(item, path, phases.get(phase_root.name))
                    result["drafts"].append(item)
        return result

    @staticmethod
    def _document_timing(
        item: dict[str, Any], path: Path, phase: PhaseRecord | None
    ) -> None:
        interval_path = path.parent / "interval.json"
        if interval_path.is_file():
            interval = json.loads(interval_path.read_text("utf-8"))
        elif phase is not None:
            step = next(
                (
                    step
                    for group in phase.groups
                    for step in group.steps
                    if step.id == item.get("step_id") or item["path"] in step.writes
                ),
                None,
            )
            interval = step.meta if step is not None else {}
        else:
            interval = {}
        if "start" not in interval or interval.get("end") is None:
            return
        start, end = interval["start"], interval["end"]
        item.update(start=start, end=end)
        parts = phase.meta.get("parts", []) if phase is not None else []
        if not parts:
            parts = [{"start": 0, "end": end}]
        item["video_ranges"] = [
            {
                "video_number": index + 1,
                "start": max(start, part["start"]) - part["start"],
                "end": min(end, part["end"]) - part["start"],
            }
            for index, part in enumerate(parts)
            if start < part["end"] and part["start"] < end
        ]

    @staticmethod
    def _document_item(path: str, phase: str, kind: str) -> dict[str, Any]:
        title = Path(path).stem
        return {
            "key": f"{phase}:{path}",
            "label": title,
            "title": title,
            "path": path,
            "phase": phase,
            "source_kind": kind,
        }

    def get_content(
        self,
        class_id: str,
        source_kind: str,
        phase: str,
        path: str,
        *,
        step_id: str | None = None,
    ) -> dict[str, Any]:
        class_id = normalize_rel_path(class_id)
        documents = self.list_documents(class_id)
        document = next(
            (
                item
                for group in documents.values()
                for item in group
                if item["path"] == path
                and item["phase"] == phase
                and item["source_kind"] == source_kind
                and item.get("step_id") == step_id
            ),
            None,
        )
        if document is None:
            raise ValueError("Unknown reader document")
        if source_kind == "draft":
            resolved = self.ctx.data_dir / "tmp" / class_id / phase / path
        else:
            resolved = (
                self.ctx.data_dir / "classes" / class_id / "phases" / phase / path
            )
        with publication_lock(resolved.parent), path_lock(resolved):
            content = resolved.read_text("utf-8")
        qa_path = (
            self.ctx.data_dir / "classes" / class_id / "phases" / "ask" / "qa.json"
        )
        qa_items = []
        if qa_path.is_file():
            with path_lock(qa_path):
                stored = json.loads(qa_path.read_text("utf-8"))
            items = stored if isinstance(stored, list) else stored.get("items", [])
            qa_items = [item for item in items if item.get("target_path") == path]
        return {
            "content": content,
            "markdown": content,
            "toc": [],
            "qa_items": qa_items,
            "readonly": source_kind == "draft",
        }
