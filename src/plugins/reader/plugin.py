"""Reader services for Markdown documents, selection actions, and Q&A."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from core import note_document as qa
from core.file_access import path_lock, publication_lock
from core.navigation import current_navigation
from core.plugin import Plugin, PluginContext
from core.scheduler.workspace import normalize_rel_path

from .types import SelectionKind

PAGE_ID = "reader:main"
PAGE_PREFIX = "reader:notes:"

TocProvider = Callable[[str], tuple[str, list[dict[str, str]]]]


class ReaderService:
    """Public reader operations for documents and request navigation.

    Notes plugins and the Q&A plugin talk to the reader only through this
    object, never through the plugin instance.
    """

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

    def show(
        self,
        *,
        title: str = "笔记",
        docs: list[dict[str, Any]] | None = None,
        active: str = "",
        page_key: str = "",
        open_page: bool = True,
        owner: str = "",
    ) -> str:
        return self._plugin.show(
            title=title,
            docs=docs,
            active=active,
            page_key=page_key,
            open_page=open_page,
            owner=owner,
        )

    def set_toc_provider(self, provider: TocProvider | None) -> None:
        with self._plugin._lock:
            self._plugin._toc_provider = provider

    def register_activity_provider(self, owner, provider):
        with self._plugin._lock:
            self._plugin._activity_providers[owner] = provider

    def unregister_activity_provider(self, owner):
        with self._plugin._lock:
            self._plugin._activity_providers.pop(owner, None)

    def register_selection_action(
        self, page: str, item: dict[str, Any], *, owner: str = ""
    ) -> dict[str, Any]:
        """Add one selection-menu item; returns the normalized item."""

        return self._plugin.register_selection_action(page, item, owner=owner)

    def unregister_selection_action(
        self, page: str = "", item_id: str = "", *, owner: str = ""
    ) -> None:
        """Remove one item, or every item registered by *owner* (item_id "")."""

        self._plugin.unregister_selection_action(page, item_id, owner=owner)

    def selection_actions(self, page: str, owner: str = "") -> list[dict[str, Any]]:
        return self._plugin.selection_actions(page, owner)

    def qa_begin(
        self,
        path: str | Path,
        *,
        question: str,
        selection: str = "",
        intensity: qa.AskIntensity = qa.AskIntensity.INSTANT,
    ) -> dict[str, Any]:
        return self._plugin.qa_begin(
            path,
            question=question,
            selection=selection,
            intensity=intensity,
        )

    def qa_finish(
        self,
        path: str | Path,
        qa_id: str,
        *,
        answer: str,
        status: qa.QaStatus = qa.QaStatus.DONE,
        collapsed: bool = True,
    ) -> dict[str, Any] | None:
        return self._plugin.qa_finish(
            path,
            qa_id,
            answer=answer,
            status=status,
            collapsed=collapsed,
        )

    def qa_set_collapsed(
        self, path: str | Path, qa_id: str, collapsed: bool
    ) -> dict[str, Any] | None:
        return self._plugin.qa_set_collapsed(path, qa_id, collapsed)

    def qa_context(
        self,
        path: str | Path,
        qa_id: str,
        *,
        before_chars: int = 2000,
        after_chars: int = 2000,
        history_chars: int = 1000,
    ) -> dict[str, Any]:
        return self._plugin.qa_context(
            path,
            qa_id,
            before_chars=before_chars,
            after_chars=after_chars,
            history_chars=history_chars,
        )

    def navigation(self, page_id: str) -> str:
        navigation = current_navigation()
        with self._plugin._lock:
            docs = self._plugin._states.get(page_id, {}).get("docs", [])
            keys = [doc["key"] for doc in docs]
        requested = navigation.doc if navigation.page == page_id else ""
        active = requested if requested in keys else keys[0] if keys else ""
        if navigation.page == page_id:
            navigation.doc = active
        return active


class ReaderPlugin(Plugin):
    id = "reader"
    requires: tuple[str, ...] = ()
    provides = ("reader",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._lock = threading.RLock()
        self._states: dict[str, dict[str, Any]] = {}
        self._activity_providers = {}
        self._toc_provider: TocProvider | None = None
        # page id → owner → item id → normalized menu item
        self._selection: dict[str, dict[str, dict[str, dict[str, Any]]]] = {}
        # item id → normalized menu item, offered on every reader page
        self._global_selection: dict[str, dict[str, Any]] = {}

        ctx.register_service("reader", ReaderService(self))

    def teardown(self) -> None:
        with self._lock:
            self._states.clear()
            self._selection.clear()
            self._global_selection.clear()
            self._activity_providers.clear()
            self._toc_provider = None

    def show(
        self,
        *,
        title: str = "笔记",
        docs: list[dict[str, Any]] | None = None,
        active: str = "",
        page_key: str = "",
        open_page: bool = True,
        owner: str = "",
    ) -> str:
        """Display *docs* in the page for *page_key*; returns the page id.

        *owner* tags every document with the plugin that supplied it, so the
        selection menu only exposes the items registered by that plugin.
        """

        page_id = self._page_id(page_key)
        cleaned: list[dict[str, Any]] = []
        for doc in docs or []:
            path = str(doc.get("path", "") or "")
            key = str(doc.get("key", "") or Path(path).stem)
            label = str(doc.get("label", "") or key)
            if not path:
                continue
            cleaned.append(
                {
                    "key": key,
                    "label": label,
                    "path": path,
                    "owner": str(doc.get("owner", "") or owner),
                }
            )

        with self._lock:
            state = self._states.setdefault(page_id, {})
            state["title"] = str(title or "")
            state["docs"] = cleaned
            state["owner"] = str(owner or "")

        if open_page:
            navigation = current_navigation()
            keys = {doc["key"] for doc in cleaned}
            requested = str(active or "")
            if not requested and navigation.page == page_id:
                requested = navigation.doc
            navigation.doc = (
                requested if requested in keys else cleaned[0]["key"] if cleaned else ""
            )
            navigation.page = page_id
        self.ctx.events.emit("reader.updated", page_id=page_id)
        return page_id

    def clear(self, page_key: str = "") -> None:
        page_id = self._page_id(page_key)
        with self._lock:
            self._states.pop(page_id, None)
            self._selection.pop(page_id, None)

    @staticmethod
    def page_id_for(page_key: str) -> str:
        return f"{PAGE_PREFIX}{page_key}" if page_key else PAGE_ID

    def _page_id(self, page_key: str) -> str:
        return self.page_id_for(str(page_key or ""))

    def list_documents(self, class_id: str) -> dict[str, list[dict[str, Any]]]:
        class_id = normalize_rel_path(class_id)
        result: dict[str, list[dict[str, Any]]] = {
            "published": [],
            "chunks": [],
            "drafts": [],
        }
        root = self.ctx.data_dir / "classes" / class_id / "phases"
        for phase_root in sorted(root.iterdir()) if root.is_dir() else []:
            if not phase_root.is_dir():
                continue
            for path in sorted(phase_root.rglob("*.md")):
                relative = path.relative_to(phase_root).as_posix()
                kind = "chunk" if "chunk" in path.stem else "published"
                result["chunks" if kind == "chunk" else "published"].append(
                    self._document_item(relative, phase_root.name, kind)
                )
        drafts = self.ctx.data_dir / "tmp" / class_id
        for phase_root in sorted(drafts.iterdir()) if drafts.is_dir() else []:
            if not phase_root.is_dir():
                continue
            for step_root in sorted(phase_root.iterdir()):
                if not step_root.is_dir():
                    continue
                for path in sorted(step_root.rglob("*.md")):
                    relative = path.relative_to(step_root).as_posix()
                    if relative.startswith("_deps/"):
                        continue
                    item = self._document_item(relative, phase_root.name, "draft")
                    item["step_id"] = step_root.name.rsplit("-", 1)[0]
                    item["path"] = f"{step_root.name}/{relative}"
                    item["key"] = f"{phase_root.name}:{item['path']}"
                    result["drafts"].append(item)
        with self._lock:
            states = [
                dict(state)
                for page_id, state in self._states.items()
                if page_id == self._page_id(class_id)
                or page_id.startswith(f"{self._page_id(class_id)}:")
            ]
        known = {
            str((root / item["phase"] / item["path"]).resolve())
            for group in ("published", "chunks")
            for item in result[group]
        }
        for state in states:
            for doc in state.get("docs", []):
                if str(Path(doc["path"]).resolve()) in known:
                    continue
                item = dict(doc)
                item.update(title=doc["label"], source_kind="published", phase="")
                result["published"].append(item)
        return result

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
        if not phase:
            resolved = Path(path)
        elif source_kind == "draft":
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
        qa_items.extend(
            {
                "id": block.id,
                "question": block.question,
                "answer": block.answer,
                "intensity": block.intensity,
                "status": block.status,
                "collapsed": block.collapsed,
            }
            for block in qa.parse_blocks(content)
        )
        return {
            "content": content,
            "markdown": qa.strip_blocks(content),
            "toc": [],
            "qa_items": qa_items,
            "readonly": source_kind == "draft",
        }

    def register_selection_action(
        self,
        page: str,
        item: Mapping[str, Any],
        *,
        owner: str = "",
    ) -> dict[str, Any]:
        """Add one selection-menu item to a reader page (or to every page).

        *page* is a page id (``reader:...``), a page key, or empty / ``"*"``
        for an item offered on every reader page.  Per-page items are gated by
        *owner* (they only appear on documents that owner supplied); global
        items are not gated and must validate the document themselves.

        Returns the normalized item.
        """

        item_id = str(item.get("id", "") or "").strip()
        action = str(item.get("action", "") or "").strip()
        if not item_id or not action:
            raise ValueError("selection item needs an id and an action")
        spec = {
            "id": item_id,
            "label": str(item.get("label", "") or item_id),
            "icon": str(item.get("icon", "") or ""),
            "action": action,
            "kind": SelectionKind(item.get("kind") or SelectionKind.ACTION),
            "placeholder": str(item.get("placeholder", "") or ""),
            "order": float(item.get("order", 0) or 0),
            "value": dict(item.get("value", {}) or {}),
            "intensities": list(item.get("intensities", []) or []),
            "owner": str(owner or item.get("owner", "") or ""),
        }
        text = str(page or "")
        with self._lock:
            if text in ("", "*"):
                self._global_selection[item_id] = spec
            else:
                page_id = self._as_page_id(text)
                per_owner = self._selection.setdefault(page_id, {})
                per_owner.setdefault(spec["owner"], {})[item_id] = spec
        self.ctx.events.emit("reader.updated", page_id=text)
        return dict(spec)

    def unregister_selection_action(
        self, page: str = "", item_id: str = "", *, owner: str = ""
    ) -> None:
        """Remove one menu item or every item registered by *owner*.

        With an empty *item_id* and a non-empty *owner* this purges that
        plugin's items from every page and from the global bucket, which is
        what plugin teardown needs.
        """

        text = str(page or "")
        if item_id:
            with self._lock:
                if text in ("", "*"):
                    self._global_selection.pop(item_id, None)
                    return
                page_id = self._as_page_id(text)
                per_owner = self._selection.get(page_id) or {}
                bucket = per_owner.get(str(owner or ""))
                if bucket:
                    bucket.pop(item_id, None)
            return
        if not owner:
            return
        with self._lock:
            for per_owner in self._selection.values():
                per_owner.pop(owner, None)
            for key, spec in list(self._global_selection.items()):
                if spec.get("owner") == owner:
                    self._global_selection.pop(key, None)
        self.ctx.events.emit("reader.updated", owner=owner)

    def selection_actions(self, page: str, owner: str = "") -> list[dict[str, Any]]:
        """Return the menu items offered on *page* for a document of *owner*."""

        page_id = self._as_page_id(page)
        with self._lock:
            per_owner = self._selection.get(page_id) or {}
            bucket = dict(per_owner.get(str(owner or "")) or {})
            merged = {**self._global_selection, **bucket}
        items = sorted(merged.values(), key=lambda spec: (spec["order"], spec["id"]))
        return [dict(spec) for spec in items]

    def _as_page_id(self, page: str) -> str:
        text = str(page or "")
        if not text:
            return PAGE_ID
        if text.startswith("reader:"):
            return text
        return self._page_id(text)

    # Q&A blocks: the reader owns the on-disk format, plugins only ask
    def qa_begin(
        self,
        path: str | Path,
        *,
        question: str,
        selection: str = "",
        intensity: qa.AskIntensity = qa.AskIntensity.INSTANT,
    ) -> dict[str, Any]:
        """Insert a *pending* Q&A block below the selected paragraph.

        Returns ``{"id", "ts", "anchored"}``.  Raises :class:`ValueError` when
        the path is not a document this reader is displaying.
        """

        return self._qa_write(
            path,
            lambda text: self._qa_insert(text, question, selection, intensity),
        )

    def _qa_insert(
        self, text: str, question: str, selection: str, intensity: qa.AskIntensity
    ) -> tuple[str, dict[str, Any]]:
        qa_id = qa.new_id()
        ts = datetime.now().strftime("%Y-%m-%d %H:%M")
        block = qa.build_block(
            qa_id,
            ts,
            status=qa.QaStatus.PENDING,
            question=question,
            answer="",
            intensity=intensity,
        )
        updated, anchored = qa.insert_block(text, block, selection)
        return updated, {"id": qa_id, "ts": ts, "anchored": anchored}

    def qa_finish(
        self,
        path: str | Path,
        qa_id: str,
        *,
        answer: str,
        status: qa.QaStatus = qa.QaStatus.DONE,
        collapsed: bool = True,
    ) -> dict[str, Any] | None:

        def mutate(text: str) -> tuple[str, dict[str, Any]]:
            block = None
            for existing in qa.parse_blocks(text):
                if existing.id == qa_id:
                    block = existing
                    break
            if block is None:
                raise ValueError("这条问答已不存在")
            replacement = qa.build_block(
                qa_id,
                block.ts,
                status=status,
                question=block.question,
                answer=answer,
                intensity=block.intensity,
                collapsed=collapsed,
            )
            updated = qa.replace_block(text, qa_id, replacement)
            if updated is None:
                raise ValueError("这条问答已不存在")
            return updated, {}

        return self._qa_write(path, mutate)

    def qa_set_collapsed(
        self, path: str | Path, qa_id: str, collapsed: bool
    ) -> dict[str, Any] | None:

        def mutate(text: str) -> tuple[str, dict[str, Any]]:
            for existing in qa.parse_blocks(text):
                if existing.id != qa_id:
                    continue
                replacement = qa.build_block(
                    qa_id,
                    existing.ts,
                    status=existing.status,
                    question=existing.question,
                    answer=existing.answer,
                    intensity=existing.intensity,
                    collapsed=bool(collapsed),
                )
                updated = qa.replace_block(text, qa_id, replacement)
                if updated is None:
                    raise ValueError("这条问答已不存在")
                return updated, {}
            raise ValueError("这条问答已不存在")

        return self._qa_write(path, mutate)

    def qa_context(
        self,
        path: str | Path,
        qa_id: str,
        *,
        before_chars: int = 500,
        after_chars: int = 500,
        history_chars: int = 1000,
    ) -> dict[str, Any]:

        resolved = self._known_path(path)
        if resolved is None:
            raise ValueError("未知的文稿路径")
        with publication_lock(resolved.parent), path_lock(resolved):
            text = resolved.read_text("utf-8")
        blocks = qa.parse_blocks(text)
        current = next((b for b in blocks if b.id == qa_id), None)
        if current is None:
            raise ValueError("未找到这条问答")

        before_text = qa.strip_blocks(text[: current.start])
        before = before_text[-before_chars:] if before_chars > 0 else ""
        after = qa.strip_blocks(text[current.end :])[: max(0, after_chars)]

        history: list[dict[str, str]] = []
        remaining = max(0, history_chars)
        for block in reversed(blocks):
            if remaining == 0:
                break
            if block.id == qa_id or block.start >= current.start:
                continue
            question = block.question[:remaining]
            remaining -= len(question)
            answer = block.answer[:remaining]
            remaining -= len(answer)
            history.append({"question": question, "answer": answer})
        history.reverse()

        return {
            "id": current.id,
            "ts": current.ts,
            "intensity": current.intensity,
            "question": current.question,
            "answer": current.answer,
            "before": before,
            "after": after,
            "history": history,
            "file_name": resolved.name,
        }

    def _qa_write(self, path: str | Path, mutate: Any) -> dict[str, Any]:
        resolved = self._known_path(path)
        if resolved is None:
            raise ValueError("未知的文稿路径")
        with publication_lock(resolved.parent), path_lock(resolved):
            text = resolved.read_text("utf-8")
            updated, info = mutate(text)
            resolved.write_text(updated, "utf-8")
        return info

    def _known_path(self, path: str | Path) -> Path | None:
        """Only documents the reader is actually displaying may be edited."""

        try:
            target = Path(path).resolve()
        except OSError:
            return None
        with self._lock:
            states = list(self._states.values())
        for state in states:
            for doc in state.get("docs") or []:
                try:
                    if Path(doc["path"]).resolve() == target:
                        return target
                except OSError:
                    continue
        return None
