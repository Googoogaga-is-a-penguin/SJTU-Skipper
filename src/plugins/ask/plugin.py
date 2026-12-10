from __future__ import annotations

import json
import threading
import uuid
from pathlib import Path
from typing import Any

from core.agent_types import AgentProfile, AgentToolName
from core.file_access import path_lock
from core.note_document import AskIntensity, QaStatus
from core.plugin import Plugin, PluginContext
from core.scheduler import (
    FileSpec,
    PhaseWorkspace,
    StepContext,
    StepGroupSpec,
    StepSpec,
)
from core.settings_spec import SettingsSpec, SettingType
from core.workspace import FileWorkspace

from .prompts import INSTANT_SYSTEM_PROMPT, RESEARCH_SYSTEM_PROMPT

ACTION = "ask.ask"


class AskService:
    def __init__(self, plugin: AskPlugin) -> None:
        self._plugin = plugin

    def ask(self, class_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._plugin.ask(class_id, payload)

    def toggle_collapse(self, class_id: str, qa_id: str, collapsed: bool) -> dict:
        return self._plugin.update_qa(class_id, qa_id, collapsed=collapsed)

    def delete_qa(self, class_id: str, qa_id: str) -> dict:
        return self._plugin.update_qa(class_id, qa_id, delete=True)


class AskPlugin(Plugin):
    id = "ask"
    requires = ("settings", "agent", "reader")
    optional_requires = ("notes",)
    provides = ("ask",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._settings = ctx.require("settings")
        self._agent = ctx.require("agent")
        self._active: set[str] = set()
        self._lock = threading.RLock()
        self._closed = False
        for role, title in (("ask_instant", "快速问答"), ("ask_research", "研究问答")):
            ctx.llm.register_role(self.id, role, title)
        for spec in _SETTING_SPECS:
            self._settings.register(spec)
        ctx.register_service("ask", AskService(self))
        ctx.events.on("scheduler.updated", self._on_scheduler)

    def _on_scheduler(self, event) -> None:
        if self._closed:
            return
        for phase in event.get("state", {}).get("phases", []):
            if phase["phase"] != "ask" or phase["state"] != "completed":
                continue
            path = self._qa_path(phase["class_id"])
            with path_lock(path):
                pending = any(
                    item["status"] == QaStatus.PENDING for item in self._read(path)
                )
            if pending:
                self._schedule(phase["class_id"])

    def teardown(self) -> None:
        with self._lock:
            self._closed = True
            active = tuple(self._active)
        for session_id in active:
            self._agent.cancel(session_id)

    def _qa_path(self, class_id: str) -> Path:
        return PhaseWorkspace(self.ctx.data_dir, class_id, "ask").resolve("qa.json")

    def _read(self, path: Path) -> list[dict]:
        return json.loads(path.read_text("utf-8")) if path.is_file() else []

    def _write(self, path: Path, items: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)

    def update_qa(
        self, class_id: str, qa_id: str, *, delete: bool = False, **values
    ) -> dict:
        path = self._qa_path(class_id)
        with path_lock(path):
            items = self._read(path)
            item = next((item for item in items if item["id"] == qa_id), None)
            if item is None:
                raise KeyError(qa_id)
            if delete:
                items.remove(item)
            else:
                item.update(values)
            self._write(path, items)
        self.ctx.events.emit("reader.updated", class_id=class_id)
        return {"ok": True, "data": item}

    def ask(self, class_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        question = str(payload.get("question") or "").strip()
        if not question:
            raise ValueError("Question must not be empty")
        target = str(payload.get("target_path") or "")
        documents = self.ctx.require("reader").list_documents(class_id)
        document = next(
            (
                doc
                for group in documents.values()
                for doc in group
                if doc["path"] == target and doc["source_kind"] != "draft"
            ),
            None,
        )
        if document is None:
            raise ValueError("Unknown published document")
        path = self._qa_path(class_id)
        item = {
            "id": uuid.uuid4().hex,
            "parent_qa_id": payload.get("parent_qa_id"),
            "target_path": target,
            "anchor_quote": str(payload.get("anchor_quote") or ""),
            "before": str(payload.get("before") or ""),
            "after": str(payload.get("after") or ""),
            "question": question,
            "answer": "",
            "intensity": str(payload.get("intensity") or AskIntensity.INSTANT),
            "status": QaStatus.PENDING,
            "collapsed": False,
        }
        with path_lock(path):
            items = self._read(path)
            if item["parent_qa_id"] and not any(
                q["id"] == item["parent_qa_id"] for q in items
            ):
                raise ValueError("Unknown parent question")
            items.append(item)
            self._write(path, items)
        self._schedule(class_id)
        self.ctx.events.emit("reader.updated", class_id=class_id)
        return {"ok": True, "data": item, "qa_id": item["id"]}

    def _schedule(self, class_id: str) -> None:
        from core.scheduler import TaskState

        with self._lock:
            phase = next(
                (
                    p
                    for p in self.ctx.scheduler.snapshot().phases
                    if p.class_id == class_id and p.phase == "ask"
                ),
                None,
            )
            if phase is not None and phase.state != TaskState.COMPLETED:
                return
            self.ctx.scheduler.create_phase(
                class_id,
                "ask",
                (StepGroupSpec("answers", (StepSpec("answer", self._run),)),),
                replace_completed=True,
            )

    def _run(self, ctx: StepContext) -> None:
        path = self._qa_path(ctx.class_id)
        while not ctx.is_cancelled():
            with path_lock(path):
                items = self._read(path)
                item = next((q for q in items if q["status"] == QaStatus.PENDING), None)
            if item is None:
                return
            session = None
            try:
                research = item["intensity"] == AskIntensity.RESEARCH
                docs = self.ctx.require("reader").list_documents(ctx.class_id)
                document = next(
                    doc
                    for group in docs.values()
                    for doc in group
                    if doc["path"] == item["target_path"]
                    and doc["source_kind"] != "draft"
                )
                spec = FileSpec(phase=document["phase"], path=document["path"])
                source = PhaseWorkspace(
                    self.ctx.data_dir, ctx.class_id, spec.phase
                ).resolve(spec.path)
                content = source.read_text("utf-8")
                frozen = ctx.workspace.path("document.md")
                frozen.write_text(content, encoding="utf-8")
                history = "\n".join(
                    f"Q: {q['question']}\nA: {q['answer']}"
                    for q in items
                    if q["target_path"] == item["target_path"]
                    and q["status"] == QaStatus.DONE
                )
                prompt = (
                    f"{content if research else item['before'] + item['anchor_quote'] + item['after']}\n\n"
                    f"{history}\n\n{item['question']}"
                )
                profile = AgentProfile(
                    name=f"ask-{item['id']}",
                    role="ask_research" if research else "ask_instant",
                    system_prompt=str(
                        self._settings.get(
                            "ask.research_prompt" if research else "ask.instant_prompt",
                            RESEARCH_SYSTEM_PROMPT
                            if research
                            else INSTANT_SYSTEM_PROMPT,
                        )
                    ),
                    tools=[AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB]
                    if research
                    else [],
                )
                with self._lock:
                    if self._closed or ctx.is_cancelled():
                        return
                    session = self._agent.create_session(
                        name=profile.name,
                        agent=profile,
                        class_id=ctx.class_id,
                        workspace=FileWorkspace(
                            {"document.md": frozen}, readonly=("document.md",)
                        ),
                        student_source=lambda question=item["question"]: (question,),
                    )
                    self._active.add(session.id)
                result = self._agent.run(session.id, prompt)
                if result.error:
                    raise RuntimeError(result.error)
                self.update_qa(
                    ctx.class_id,
                    item["id"],
                    answer=result.final_message.strip(),
                    status=QaStatus.DONE,
                    collapsed=True,
                )
            except Exception as exc:
                self.ctx.logger.exception("Question answering failed")
                self.update_qa(
                    ctx.class_id, item["id"], answer=str(exc), status=QaStatus.ERROR
                )
            finally:
                if session is not None:
                    self._agent.close(session.id)
                    with self._lock:
                        self._active.discard(session.id)


_SETTING_SPECS: list[SettingsSpec] = [
    SettingsSpec(
        key="ask.before_chars",
        label="前文上限（字符）",
        type=SettingType.INT,
        default=2000,
        group="提问",
        section="提问上下文",
        order=10,
        description="选中段落之前的笔记内容．",
    ),
    SettingsSpec(
        key="ask.after_chars",
        label="后文上限（字符）",
        type=SettingType.INT,
        default=2000,
        group="提问",
        section="提问上下文",
        order=20,
        description="选中段落之后的笔记内容．",
    ),
    SettingsSpec(
        key="ask.history_chars",
        label="历史问答上限（字符）",
        type=SettingType.INT,
        default=1000,
        group="提问",
        section="提问上下文",
        order=30,
        description="同一条笔记中的此前问答记录．",
    ),
    SettingsSpec(
        key="ask.selection_chars",
        label="选中内容上限（字符）",
        type=SettingType.INT,
        default=800,
        group="提问",
        section="提问上下文",
        order=0,
        description="超出上限的选中内容不会发送给模型．",
    ),
    SettingsSpec(
        key="ask.instant_prompt",
        label="快速模式提示词",
        type=SettingType.TEXT,
        default=INSTANT_SYSTEM_PROMPT,
        group="提问",
        section="回答提示词",
        order=100,
        description="快速模式不使用工具，一次生成回答．留空时使用默认提示词．",
    ),
    SettingsSpec(
        key="ask.research_prompt",
        label="研究模式提示词",
        type=SettingType.TEXT,
        default=RESEARCH_SYSTEM_PROMPT,
        group="提问",
        section="回答提示词",
        order=110,
        description="研究模式使用只读工具查阅资料．留空时使用默认提示词．",
    ),
]


__all__ = ["ACTION", "AskPlugin"]
