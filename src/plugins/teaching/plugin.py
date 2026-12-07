"""Guide a lesson via strict note->plan->teaching gates and 3-stage Socratic discovery."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import partial
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from core.agent_activity import apply_execution_event, execution_agent
from core.agent_extensions import AgentCompletionHook, AgentExtension
from core.agent_types import (
    AgentEvent,
    AgentEventType,
    AgentRunResult,
    AgentToolName,
    ExecutionBlockStatus,
    ExecutionRole,
    ExecutionStatus,
)
from core.file_access import publication_lock
from core.navigation import current_navigation
from core.note_document import strip_blocks
from core.plugin import Plugin, PluginContext
from core.ui import BlockType, Side
from core.workspace import FileWorkspace
from plugins.conversation.plugin import MISSING_CONVERSATION

from .guide import (
    PLAN_DRAFT_JSON_NAME,
    PLAN_DRAFT_MD_NAME,
    PLAN_JSON_NAME,
    PLAN_MD_NAME,
    STAGE_LABELS,
    ActiveStageView,
    AssessmentResult,
    DiscoveryPlan,
    DiscoveryProgress,
    DiscoveryUnit,
    Stage,
    TeachingTurn,
    Verdict,
    assessment_input,
    format_stage_entry,
    parse_assessment_result,
    parse_discovery_plan,
    render_plan_markdown,
    resolve_stage_view,
    split_question,
)
from .prompts import (
    ASSESS_PROMPT,
    PLAN_INSTRUCTION,
    PREREQUISITE_PROMPT,
    REVIEW_INSTRUCTION,
    REVIEW_PROMPT,
    SOCRATIC_STAGE_PROMPT,
    TUTOR_PROMPT,
)

if TYPE_CHECKING:
    from plugins.conversation.plugin import Conversation

KIND = "teaching"
PLAN_ROLE = "teaching_plan"
REVIEW_ROLE = "teaching_review"
ASSESS_ROLE = "teaching_assess"
NOTE_KNOWLEDGE_NAME = "note_knowledge.md"
LECTURE_SOURCE_NAME = "lecture_source.md"
HISTORY_NAME = "history.jsonl"
HISTORY_CHARS = 8000
REVIEW_ROUNDS = 3
READ_TOOLS = (AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB)


class TeachingAction(StrEnum):
    PRACTICE = "teaching.practice"
    PAUSE = "teaching.pause"
    HINT = "teaching.hint"
    EXPLAIN = "teaching.explain"
    SKIP = "teaching.skip"
    PREREQUISITE = "teaching.prerequisite"


@dataclass(slots=True)
class ActiveRun:
    session_id: str
    steer: bool
    agents: dict[str, Any]
    last_refresh: float = 0
    interrupted: bool = False


def _recent_history(messages: list[dict[str, Any]]) -> str:
    remaining = HISTORY_CHARS
    history = []
    for row in reversed(messages):
        if row["role"] not in {"user", "assistant"} or not row.get("text"):
            continue
        text = row["text"][-remaining:]
        history.append(
            json.dumps({"role": row["role"], "text": text}, ensure_ascii=False)
        )
        remaining -= len(text)
        if not remaining:
            break
    return "\n".join(reversed(history))


def _has_meaningful_body(markdown_text: str) -> bool:
    if markdown_text.startswith("> 生成中，未审阅"):
        return False
    return any(
        line.strip() and not line.lstrip().startswith("#")
        for line in markdown_text.splitlines()
    )



def _validate_plan_completion(context: dict[str, Any]) -> dict[str, str] | None:
    workspace = context.get("workspace") or {}
    plan_file = workspace.get(PLAN_JSON_NAME)
    if not plan_file:
        return None
    try:
        content = Path(plan_file).read_text("utf-8")
    except OSError:
        return {"continue": "未能读取 plan.json．请将完整教案保存至 plan.json 后调用 request_review．"}
    if not content.strip():
        return {"continue": "plan.json 为空．请写入结构化教案 JSON 并调用 request_review．"}
    try:
        parse_discovery_plan(content)
    except ValueError as exc:
        return {
            "continue": f"plan.json 结构校验未通过：{exc} 请修正 plan.json 后重新调用 request_review 通过审阅．"
        }
    return None


class TeachingPlugin(Plugin):
    id = KIND
    requires = ("agent", "conversation")
    optional_requires = ("learning", "notes")
    provides = ("teaching.page",)
    action_namespace = KIND

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.agent = ctx.require("agent")
        self.conversations = ctx.require("conversation")
        self._lock = Lock()
        self._active: dict[str, ActiveRun] = {}
        self._activities: WeakKeyDictionary[Conversation, ActiveRun] = (
            WeakKeyDictionary()
        )
        self._stopping = False
        for role, title in (
            (KIND, "交互式教学"),
            (PLAN_ROLE, "教学教案写作"),
            (REVIEW_ROLE, "教学教案审阅"),
            (ASSESS_ROLE, "探索阶段评阅"),
        ):
            ctx.llm.register_role(self.id, role, title)

        self.agent.register_extension(
            self.id,
            AgentExtension(
                id="plan_schema",
                roles=(PLAN_ROLE,),
                completion_hooks=(
                    AgentCompletionHook(
                        id="validate_plan",
                        handler=_validate_plan_completion,
                    ),
                ),
            ),
        )
        learning = ctx.service("learning")
        if learning is not None:
            learning.sync_extensions()

        ctx.register_service("teaching.page", self._page)
        self.conversations.register_provider(
            KIND, self._reply, render=self._render, interrupt=self._interrupt
        )
        ctx.ui.register_action("teaching.start", self._start, plugin_id=self.id)
        ctx.ui.register_action("teaching.plan", self._plan, plugin_id=self.id)
        ctx.ui.register_action(
            "teaching.read_plan", partial(self._open_page, "plan"), plugin_id=self.id
        )
        ctx.ui.register_action(
            "teaching.logs", partial(self._open_page, "logs"), plugin_id=self.id
        )
        for action in TeachingAction:
            ctx.ui.register_action(
                action, partial(self._action, action), plugin_id=self.id
            )
        ctx.ui.add_tab(Side.RIGHT, KIND, "交互式教学", order=21, plugin_id=self.id)
        ctx.ui.add_toolbox_item(
            KIND, "teaching.entry", "", render=self._entry, plugin_id=self.id
        )

    def teardown(self) -> None:
        with self._lock:
            self._stopping = True
            sessions = tuple(run.session_id for run in self._active.values())
        for session_id in sessions:
            try:
                self.agent.cancel(session_id)
            except KeyError:
                pass
            except RuntimeError:
                self.ctx.logger.exception(
                    "Could not cancel teaching run %s", session_id
                )
        self.agent.unregister_extensions(self.id)
        self.conversations.unregister_provider(KIND)

    # ------------------------------------------------------------------
    # Gate checks & file loaders
    # ------------------------------------------------------------------
    def _has_published_note(self, sid: str) -> bool:
        if not sid or sid == "boot":
            return False
        notes_dir = self.ctx.data_dir / "sessions" / sid / "notes"
        knowledge = notes_dir / NOTE_KNOWLEDGE_NAME
        if not knowledge.is_file():
            return False
        try:
            with publication_lock(notes_dir):
                text = strip_blocks(knowledge.read_text("utf-8")).strip()
        except OSError:
            return False
        return _has_meaningful_body(text)

    def _has_published_plan(self, conversation: Conversation | None) -> bool:
        if conversation is None or conversation.kind != KIND:
            return False
        return (conversation.directory / PLAN_JSON_NAME).is_file()

    def _source_workspace(
        self, sid: str, directory: Path, *, include_plan: Path | None = None
    ) -> FileWorkspace:
        """Gate 1: strictly require published ``note_knowledge.md`` (no raw fallback)."""
        notes_dir = self.ctx.data_dir / "sessions" / sid / "notes"
        knowledge = notes_dir / NOTE_KNOWLEDGE_NAME
        if not knowledge.is_file():
            raise ValueError(
                "该课次尚未生成完整知识笔记．请先完成完整笔记生成后再生成教案．"
            )
        with publication_lock(notes_dir):
            raw_text = knowledge.read_text("utf-8")
        cleaned = strip_blocks(raw_text).strip()
        if cleaned.startswith("> 生成中，未审阅"):
            raise ValueError(
                "该课次完整知识笔记正在生成中，尚未通过审阅发布．请等待笔记发布后再生成教案．"
            )
        if not _has_meaningful_body(cleaned):
            raise ValueError(
                "该课次完整知识笔记内容为空．请先生成有效的完整知识笔记．"
            )

        note_copy = directory / NOTE_KNOWLEDGE_NAME
        note_copy.write_text(cleaned + "\n", "utf-8")
        files: dict[str, Path] = {NOTE_KNOWLEDGE_NAME: note_copy}

        # Optional read-only raw lecture source alongside note_knowledge.md (never a fallback!)
        lecture_src = self.ctx.data_dir / "sessions" / sid / LECTURE_SOURCE_NAME
        if lecture_src.is_file():
            src_copy = directory / LECTURE_SOURCE_NAME
            src_copy.write_text(lecture_src.read_text("utf-8"), "utf-8")
            files[LECTURE_SOURCE_NAME] = src_copy

        if include_plan is not None and include_plan.is_file():
            plan_copy = directory / PLAN_MD_NAME
            plan_copy.write_text(include_plan.read_text("utf-8"), "utf-8")
            files[PLAN_MD_NAME] = plan_copy

        return FileWorkspace(files, readonly=tuple(files))

    def _require_plan(self, conversation: Conversation) -> DiscoveryPlan:
        """Gate 2: strictly require both published ``note_knowledge.md`` and ``plan.json``."""
        sid = conversation.context["session_id"]
        if not self._has_published_note(sid):
            raise ValueError(
                "该课次尚未生成完整知识笔记．请先生成完整笔记并编写教案后再开始教学．"
            )
        plan_path = conversation.directory / PLAN_JSON_NAME
        if not plan_path.is_file():
            raise ValueError(
                "该课次尚未生成教案．请先点击「生成教案」并通过审阅后再开始交互式教学．"
            )
        return parse_discovery_plan(plan_path.read_text("utf-8"))

    def _load_plan_optional(self, conversation: Conversation | None) -> DiscoveryPlan | None:
        if conversation is None or conversation.kind != KIND:
            return None
        path = conversation.directory / PLAN_JSON_NAME
        if not path.is_file():
            return None
        try:
            return parse_discovery_plan(path.read_text("utf-8"))
        except ValueError:
            return None

    # ------------------------------------------------------------------
    # Pages & UI
    # ------------------------------------------------------------------
    def _open_page(self, kind: str, _payload: dict) -> dict:
        sid = current_navigation().class_id
        if not sid:
            return {"ok": False, "message": "请先选择课次．"}
        return {"ok": True, "open_page": self._page(sid, kind)}

    def _page(self, sid: str, kind: str) -> str:
        page = f"teaching:{kind}:{sid}"
        title, render_page = (
            ("Agent 日志", self._render_logs)
            if kind == "logs"
            else ("教案", self._render_plan)
        )
        conversation = self.conversations.get(sid)
        navigation = current_navigation()
        label = (
            conversation.context.get("session_title")
            if conversation is not None and conversation.kind == KIND
            else navigation.class_meta.get("label")
            if navigation.class_id == sid
            else ""
        )
        with self._lock:
            if not self.ctx.ui.has_page(page):
                self.ctx.ui.add_page(
                    page,
                    f"{title} · {label or sid}",
                    render=partial(render_page, sid),
                    plugin_id=self.id,
                )
        return page

    def _render_plan(self, sid: str) -> list[dict]:
        conversation = self.conversations.get(sid)
        draft_md = plan_md = ""
        if conversation is not None and conversation.kind == KIND:
            directory = conversation.directory

            def read(name: str) -> str:
                try:
                    return (directory / name).read_text("utf-8")
                except FileNotFoundError:
                    return ""

            with self._lock:
                draft_md = read(PLAN_DRAFT_MD_NAME)
                if not draft_md.strip():
                    raw_draft = read(PLAN_DRAFT_JSON_NAME)
                    if raw_draft.strip():
                        try:
                            draft_md = render_plan_markdown(
                                parse_discovery_plan(raw_draft)
                            )
                        except ValueError:
                            draft_md = f"```json\n{raw_draft.strip()}\n```"
                plan_md = read(PLAN_MD_NAME)
                if not plan_md.strip():
                    raw_plan = read(PLAN_JSON_NAME)
                    if raw_plan.strip():
                        try:
                            plan_md = render_plan_markdown(
                                parse_discovery_plan(raw_plan)
                            )
                        except ValueError:
                            plan_md = ""

        if not draft_md.strip():
            if plan_md:
                return [{"type": BlockType.MARKDOWN, "text": plan_md}]
            return [{"type": BlockType.TEXT, "text": "没有教案．"}]
        blocks: list[dict] = [
            {"type": BlockType.TEXT, "text": "教案草稿"},
            {"type": BlockType.MARKDOWN, "text": draft_md},
        ]
        if plan_md:
            blocks.append(
                {
                    "type": BlockType.DISCLOSURE,
                    "title": "审阅通过的教案",
                    "blocks": [{"type": BlockType.MARKDOWN, "text": plan_md}],
                }
            )
        return blocks

    def _start(self, _payload: dict) -> dict:
        navigation = current_navigation()
        sid = navigation.class_id
        if not sid:
            return {"ok": False, "message": "请先选择课次．"}
        try:
            self._ensure_conversation(sid)
        except ValueError:
            return {"ok": False, "message": "课次 ID 无效．请重新选择课次．"}
        return {"ok": True, "open_page": f"conversation:{sid}"}

    def _ensure_conversation(self, sid: str) -> None:
        meta = current_navigation().class_meta
        label = meta.get("label") or sid
        self.conversations.open_teaching(
            sid,
            f"{label} 交互式教学",
            {"session_title": label, "course": meta.get("name")},
        )

    def _render(self, conversation: Conversation, messages: list[dict]) -> list[dict]:
        turn = TeachingTurn.from_messages(messages)
        plan = self._load_plan_optional(conversation)
        active = resolve_stage_view(plan, turn.progress) if plan else None
        answering = turn.prerequisite or active is not None
        return [
            {
                "type": BlockType.AGENT_ACTIVITY,
                "id": "teaching.composer",
                "composer_only": True,
                "send_action": "conversation.send",
                "send_values": {"conversation_id": conversation.id},
                "send_to_agent": False,
                "send_label": "提交思考" if answering else "发送",
                "input_label": "思考与推导" if answering else "消息",
            },
        ]

    def _render_logs(self, sid: str) -> list[dict]:
        conversation = self.conversations.get(sid)
        with self._lock:
            run = (
                self._activities.get(conversation) if conversation is not None else None
            )
            if run is None:
                return [{"type": BlockType.TEXT, "text": "没有 Agent 日志．"}]
            agents = [
                {**agent, "blocks": list(agent["blocks"])}
                for agent in run.agents.values()
            ]
        return [
            {
                "type": BlockType.AGENT_ACTIVITY,
                "id": "teaching.activity",
                "agents": agents,
            }
        ]

    def _entry(self) -> list[dict]:
        sid = current_navigation().class_id
        if not sid:
            return []
        conversation = self.conversations.get(sid)
        if conversation is not None and conversation.kind != KIND:
            return []

        has_note = self._has_published_note(sid)
        plan = self._load_plan_optional(conversation)
        has_plan = plan is not None
        turn = TeachingTurn.from_messages(
            conversation.messages() if conversation else []
        )
        progress = turn.progress
        active_view = resolve_stage_view(plan, progress) if plan else None
        busy = self.conversations.is_busy(sid)

        values = escape(
            json.dumps({"conversation_id": sid, "turn": turn.index}), quote=True
        )

        def button(
            label: str,
            action: str,
            style: str = "btn-solid theme-secondary",
            *,
            write: bool = True,
            extra_disabled: bool = False,
        ) -> str:
            disabled = " disabled" if (write and busy) or extra_disabled else ""
            return (
                f'<button type="button" class="{style}" data-action="{action}" '
                f'data-value="{values}"{disabled}>{label}</button>'
            )

        def panel(title: str, buttons: list[str], status: str = "") -> dict:
            badge = (
                f'<span class="badge theme-secondary" role="status">{escape(status)}</span>'
                if status
                else ""
            )
            return {
                "type": BlockType.HTML,
                "html": f"""<section class="sidebar-section" aria-label="{title}">
              <div class="d-flex align-items-center justify-content-between gap-2">
                <h3 class="ui-title mb-0">{title}</h3>
                {badge}
              </div>
              <div class="d-flex flex-wrap align-items-center gap-2 mt-3">
                {"".join(buttons)}
              </div>
            </section>""",
            }

        dialogue = [
            button(
                "打开教学对话",
                "teaching.start",
                "btn-outline theme-primary",
                write=False,
            ),
            button(
                "查看 Agent 日志",
                "teaching.logs",
                "btn-outline theme-secondary",
                write=False,
            ),
        ]
        if active_view is not None:
            dialogue.extend(
                [
                    button("跳过本单元", TeachingAction.SKIP, extra_disabled=not has_plan),
                    button("暂停探索", TeachingAction.PAUSE, extra_disabled=not has_plan),
                ]
            )
        else:
            label = "开始自主探索"
            if progress is not None and plan is not None:
                label = (
                    "继续探索"
                    if progress.unit < len(plan.units)
                    else "重做探索"
                )
            dialogue.append(
                button(
                    label,
                    TeachingAction.PRACTICE,
                    "btn-solid theme-primary",
                    extra_disabled=not (has_note and has_plan),
                )
            )
        if turn.question and has_plan:
            dialogue.extend(
                [
                    button("给提示", TeachingAction.HINT),
                    button("揭晓当前步", TeachingAction.EXPLAIN),
                ]
            )
        if has_plan and not turn.prerequisite:
            dialogue.append(button("检查前置知识", TeachingAction.PREREQUISITE))

        if not has_note:
            status = "需先生成完整笔记"
        elif not has_plan:
            status = "需先生成教案"
        elif progress is not None and plan is not None:
            if progress.unit >= len(plan.units):
                status = "自主探索已完成"
            elif progress.paused:
                status = "探索已暂停（自由问答中）"
            elif active_view is not None:
                status = (
                    f"单元 {active_view.unit_index + 1}/{active_view.total_units} · "
                    f"{STAGE_LABELS[active_view.stage]}"
                )
            else:
                status = ""
        else:
            status = "教案就绪"

        plan_status = "" if has_note else "等待完整笔记发布"
        return [
            panel("教学对话", dialogue, status),
            panel(
                "苏格拉底教案",
                [
                    button(
                        "查看教案",
                        "teaching.read_plan",
                        "btn-outline theme-primary",
                        write=False,
                    ),
                    button(
                        "重写教案" if has_plan else "生成教案",
                        "teaching.plan",
                        "btn-solid theme-primary",
                        extra_disabled=not has_note,
                    ),
                ],
                plan_status,
            ),
        ]

    # ------------------------------------------------------------------
    # Session & Execution helpers
    # ------------------------------------------------------------------
    def _plan(self, payload: dict) -> dict:
        navigation = current_navigation()
        sid = str(payload.get("conversation_id") or navigation.class_id)
        if sid and not self._has_published_note(sid):
            return {
                "ok": False,
                "message": "该课次尚未生成完整知识笔记．请先完成完整笔记生成后再生成教案．",
            }
        return self._submit(payload, self._generate_plan)

    def _submit(self, payload: dict, work: Callable[[Conversation], None]) -> dict:
        navigation = current_navigation()
        sid = str(payload.get("conversation_id") or navigation.class_id)
        conversation = self.conversations.get(sid)
        if conversation is None and sid and sid == navigation.class_id:
            self._ensure_conversation(sid)
        elif conversation is None or conversation.kind != KIND:
            return {"ok": False, "message": MISSING_CONVERSATION}
        result = self.conversations.submit(sid, work)
        if result["ok"]:
            result["open_page"] = f"conversation:{sid}"
        return result

    @contextmanager
    def _session(
        self,
        conversation: Conversation,
        workspace: FileWorkspace,
        *,
        role: str,
        system: str = "",
        target: str = "",
        review: str = "",
        steer: bool = False,
    ) -> Generator[ActiveRun]:
        with self._lock:
            if self._stopping:
                raise RuntimeError("交互式教学已停止．")
        session = self.agent.create_session(
            name=conversation.title,
            class_id=conversation.context["session_id"],
            role=role,
            system_prompt=system,
            workspace=workspace,
            student_source=partial(self.conversations.user_messages, conversation.id)
            if role == KIND
            else None,
            tools=(
                [*READ_TOOLS, AgentToolName.WRITE, AgentToolName.EDIT]
                if target
                else list(READ_TOOLS)
                if workspace.names
                else []
            ),
            meta={
                "review": {
                    "role": REVIEW_ROLE,
                    "system": REVIEW_PROMPT,
                    "prompt": review,
                    "targets": [target],
                    "sources": list(workspace.readonly),
                    "maxRounds": REVIEW_ROUNDS,
                }
            }
            if target
            else None,
        )
        if role == PLAN_ROLE:
            operation = "生成教案"
        else:
            operation = "阶段评阅" if role == ASSESS_ROLE else "苏格拉底引导"
        writer = execution_agent(
            "main", ExecutionRole.WRITER, "交互式教学", session.model
        )
        writer["operation"] = operation
        active = ActiveRun(session.id, steer, {"main": writer})
        try:
            with self._lock:
                if self._stopping:
                    raise RuntimeError("交互式教学已停止．")
                self._active[conversation.id] = active
                self._activities[conversation] = active
            self.ctx.ui.refresh("teaching.activity")
            yield active
        except Exception:
            self._finish_activity(active, ExecutionStatus.FAILED)
            raise
        else:
            self._finish_activity(active, writer["status"])
        finally:
            with self._lock:
                self._active.pop(conversation.id, None)
            self.agent.close(session.id)

    def _finish_activity(self, active: ActiveRun, status: ExecutionStatus) -> None:
        with self._lock:
            if active.interrupted:
                status = ExecutionStatus.CANCELLED
            active.agents["main"]["status"] = status
            for agent in active.agents.values():
                if agent["status"] == ExecutionStatus.RUNNING:
                    agent["status"] = status
                agent["blocks"] = [
                    {**block, "status": ExecutionBlockStatus(agent["status"])}
                    if block["status"]
                    in (ExecutionBlockStatus.RUNNING, ExecutionBlockStatus.STREAMING)
                    else block
                    for block in agent["blocks"]
                ]
        self.ctx.ui.refresh("teaching.activity")

    def _run(
        self,
        conversation: Conversation,
        active: ActiveRun,
        instruction: str,
        *,
        on_file: Callable[[dict[str, Any]], None] | None = None,
    ) -> AgentRunResult:
        def on_event(event: AgentEvent) -> None:
            if event.type == AgentEventType.RUN_READY:
                self.conversations.interrupt_pending(conversation.id)
            if event.type == AgentEventType.FILE and on_file is not None:
                on_file(event.data or {})
            if event.type not in (
                AgentEventType.EXECUTION,
                AgentEventType.FILE,
                AgentEventType.REVIEWER,
            ):
                return
            with self._lock:
                apply_execution_event(
                    active.agents, event.type, event.data, reviewer_label="教学教案审阅"
                )
                now = monotonic()
                refresh = (
                    now - active.last_refresh >= 0.25
                    or event.type != AgentEventType.EXECUTION
                )
                if refresh:
                    active.last_refresh = now
            if refresh:
                self.ctx.ui.refresh("teaching.activity")

        result = self.agent.run(active.session_id, instruction, on_event=on_event)
        with self._lock:
            active.agents["main"]["status"] = (
                ExecutionStatus.FAILED if result.error else ExecutionStatus.COMPLETED
            )
        return result

    def _interrupt(self, conversation: Conversation, text: str) -> bool:
        with self._lock:
            active = self._active.get(conversation.id)
            if active is None or active.interrupted or self._stopping:
                return False
            if not active.steer:
                active.interrupted = True
        if not active.steer:
            self.agent.cancel(active.session_id)
            return False
        return self.agent.message(active.session_id, text)["accepted"]

    # ------------------------------------------------------------------
    # Plan generation & review gate
    # ------------------------------------------------------------------
    def _generate_plan(self, conversation: Conversation) -> None:
        sid = conversation.context["session_id"]
        with TemporaryDirectory(prefix="skipper-teaching-") as root:
            directory = Path(root)
            workspace = self._source_workspace(sid, directory)
            candidate_json = conversation.directory / PLAN_DRAFT_JSON_NAME
            draft_md_path = conversation.directory / PLAN_DRAFT_MD_NAME
            published_json = conversation.directory / PLAN_JSON_NAME
            published_md = conversation.directory / PLAN_MD_NAME

            candidate_json.write_text("", "utf-8")
            workspace.register(PLAN_JSON_NAME, candidate_json)

            def update_draft_preview(data: dict[str, Any]) -> None:
                if data.get("file") != PLAN_JSON_NAME:
                    return
                content = str(data.get("content") or "")
                with self._lock:
                    try:
                        parsed = parse_discovery_plan(content)
                        draft_md_path.write_text(
                            render_plan_markdown(parsed), "utf-8"
                        )
                    except ValueError:
                        if content.strip():
                            draft_md_path.write_text(
                                f"```json\n{content.strip()}\n```", "utf-8"
                            )
                self.ctx.ui.refresh("teaching.plan_draft")

            with self._session(
                conversation,
                workspace,
                role=PLAN_ROLE,
                target=PLAN_JSON_NAME,
                review=REVIEW_INSTRUCTION,
            ) as active:
                result = self._run(
                    conversation,
                    active,
                    PLAN_INSTRUCTION,
                    on_file=update_draft_preview,
                )
                with self._lock:
                    if active.interrupted or self._stopping:
                        return
                    if result.error:
                        raise RuntimeError(result.error)
                    content = candidate_json.read_text("utf-8")
                    if not result.review_passed:
                        raise RuntimeError("教案未通过审阅．")
                    if not content.strip():
                        raise RuntimeError("教案为空．请重新生成．")
                    plan = parse_discovery_plan(content)
                    rendered = render_plan_markdown(plan)

                    tmp_json = published_json.with_suffix(".json.tmp")
                    tmp_json.write_text(content, "utf-8")
                    os.replace(tmp_json, published_json)

                    tmp_md = published_md.with_suffix(".md.tmp")
                    tmp_md.write_text(rendered, "utf-8")
                    os.replace(tmp_md, published_md)

                    candidate_json.unlink(missing_ok=True)
                    draft_md_path.unlink(missing_ok=True)

        self._say(
            conversation,
            f"已依据知识笔记生成并通过审阅《{plan.title}》教案（共 {len(plan.units)} 个核心探索单元）．点击「开始自主探索」即可按动机引出、命题猜想与自主证明三阶段展开学习，也可直接提问交流．",
        )

    # ------------------------------------------------------------------
    # Learning write-back helper
    # ------------------------------------------------------------------
    def _record_learning_direct(
        self, topic: str, level: str, evidence: str
    ) -> None:
        learning = self.ctx.service("learning")
        if learning is None or not topic.strip() or not evidence.strip():
            return
        try:
            learning.record(topic.strip(), level, evidence.strip())
        except Exception:
            self.ctx.logger.exception("Failed to write learning mastery for %s", topic)

    def _record_unit_mastery(
        self, unit: DiscoveryUnit, progress: DiscoveryProgress
    ) -> None:
        if progress.revealed:
            level = "impression"
            evidence = f"学生在交互式探索「{unit.topic}」时借助了答案揭晓完成学习，尚需巩固独立表述与推导细节．"
        elif progress.hints_used == 0:
            level = "proficient"
            evidence = f"学生在无提示条件下自主发现动机、准确提出命题并独立完成了「{unit.topic}」的证明．"
        else:
            level = "understand"
            evidence = f"学生在苏格拉底反例与提示引导下完成了「{unit.topic}」的命题构造与证明推导．"
        self._record_learning_direct(unit.topic, level, evidence)

    # ------------------------------------------------------------------
    # Dialogue & Socratic discovery state machine
    # ------------------------------------------------------------------
    def _reply(self, conversation: Conversation, text: str) -> None:
        # Enforce strict Gate 1 (note_knowledge.md) + Gate 2 (plan.json)
        plan = self._require_plan(conversation)
        messages = conversation.messages()
        turn = TeachingTurn.from_messages(messages)
        active_view = resolve_stage_view(plan, turn.progress)

        if turn.prerequisite:
            self._handle_prerequisite_reply(
                conversation, messages[:-1], turn, active_view, turn.progress, text
            )
            return

        if active_view is not None and turn.progress is not None:
            self._assess_and_guide(
                conversation, messages[:-1], plan, turn.progress, active_view, text
            )
            return

        self._free_tutor(conversation, messages[:-1], text)

    def _handle_prerequisite_reply(
        self,
        conversation: Conversation,
        messages: list[dict],
        turn: TeachingTurn,
        active_view: ActiveStageView | None,
        progress: DiscoveryProgress | None,
        text: str,
    ) -> None:
        prereq_topic = turn.prerequisite_topic or (
            active_view.unit.prerequisites[0]
            if active_view and active_view.unit.prerequisites
            else ""
        )
        # Grade prerequisite understanding if a topic is known
        if prereq_topic:
            assess_payload = json.dumps(
                {
                    "stage": "prerequisite",
                    "question": turn.question,
                    "stage_goal": f"检验前置知识「{prereq_topic}」的核心含义或用法",
                    "reference": f"准确说明或运用前置概念「{prereq_topic}」",
                    "student_reply": text,
                },
                ensure_ascii=False,
            )
            with self._session(
                conversation, FileWorkspace(), role=ASSESS_ROLE, system=ASSESS_PROMPT
            ) as run:
                assess_res = self._run(conversation, run, assess_payload)
            if run.interrupted:
                return
            if not assess_res.error:
                try:
                    parsed = parse_assessment_result(assess_res.final_message)
                except ValueError:
                    parsed = None
                if parsed is not None and parsed.verdict != Verdict.QUESTION:
                    level_map = {
                        Verdict.ACHIEVED: (
                            "understand",
                            f"学生在前置知识检查中准确阐述了「{prereq_topic}」的核心条件．",
                        ),
                        Verdict.PARTIAL: (
                            "impression",
                            f"学生对前置知识「{prereq_topic}」有初步印象，但关键条件表述尚不完整．",
                        ),
                        Verdict.MISCONCEPTION: (
                            "unfamiliar",
                            f"学生在前置知识检查中对「{prereq_topic}」存在概念偏差，需要补充铺垫．",
                        ),
                        Verdict.STUCK: (
                            "unfamiliar",
                            f"学生在前置知识检查中明确表示尚不熟悉「{prereq_topic}」．",
                        ),
                    }
                    lvl, ev = level_map[parsed.verdict]
                    self._record_learning_direct(prereq_topic, lvl, ev)

        prompt = (
            "学生正在回答前置知识诊断题．请针对学生的回答简明补足或确认该前置知识，不泄露出后续待探索定理的证明答案．\n"
            f"前置诊断题：{turn.question}\n"
            f"学生回答：{text}"
        )
        reply = self._run_isolated_socratic_tutor(
            conversation,
            messages,
            prompt,
            extra_system="简明澄清前置概念，不得提前揭晓当前探索单元的未达结论或证明．",
            steer=False,
        )
        if reply is None:
            return
        if active_view is not None and progress is not None:
            self._say(
                conversation,
                reply,
                question=active_view.prompt_question,
                progress=progress,
            )
        else:
            body, question = split_question(reply)
            self._say(conversation, body, question=question, progress=progress)

    def _assess_and_guide(
        self,
        conversation: Conversation,
        messages: list[dict],
        plan: DiscoveryPlan,
        progress: DiscoveryProgress,
        view: ActiveStageView,
        text: str,
    ) -> None:
        with self._session(
            conversation, FileWorkspace(), role=ASSESS_ROLE, system=ASSESS_PROMPT
        ) as run:
            result = self._run(conversation, run, assessment_input(view, text))
        if run.interrupted:
            return
        if result.error:
            raise RuntimeError(result.error)
        try:
            assessment = parse_assessment_result(result.final_message)
        except ValueError as exc:
            raise ValueError("未能评阅当前思考．请重试．") from exc

        if assessment.verdict == Verdict.ACHIEVED:
            self._advance_stage(conversation, plan, progress, view)
            return

        if assessment.verdict == Verdict.QUESTION:
            instruction = (
                f"{view.public_context}\n\n"
                f"当前探索阶段：{STAGE_LABELS[view.stage]}\n"
                f"当前引导问题：{view.prompt_question}\n"
                f"学生提出的问题：{text}\n\n"
                "请用苏格拉底式启发或概念澄清解答学生的疑问，绝对不得提前说出当前阶段尚未由学生自己得出的结论或证明步骤．"
            )
            reply = self._run_isolated_socratic_tutor(
                conversation, messages, instruction, steer=False
            )
            if reply is not None:
                self._say(
                    conversation,
                    reply,
                    question=view.prompt_question,
                    progress=progress,
                    show_question=False,
                )
            return

        # Verdict is PARTIAL, MISCONCEPTION, or STUCK -> Pure Socratic counterexample / probe
        probes = (
            "\n可用边界反例方向：" + "；".join(view.boundary_probes)
            if view.boundary_probes
            else ""
        )
        instruction = (
            f"{view.public_context}\n\n"
            f"当前探索阶段：{STAGE_LABELS[view.stage]}\n"
            f"当前阶段目标：{view.goal}\n"
            f"当前向学生提出的问题：{view.prompt_question}\n"
            f"学生本轮回答：{text}\n"
            f"独立评阅诊断（{assessment.verdict}）：{assessment.gap_or_flaw or '尚未触及关键点'}{probes}\n\n"
            "请构造一个精炼的具体反例、退化情形或聚焦反问，引导学生自己发现上述缺口或下一步方向，严禁直接给出标准答案．"
        )
        reply = self._run_isolated_socratic_tutor(
            conversation, messages, instruction, steer=False
        )
        if reply is not None:
            self._say(
                conversation,
                reply,
                question=view.prompt_question,
                progress=progress,
                show_question=False,
            )

    def _advance_stage(
        self,
        conversation: Conversation,
        plan: DiscoveryPlan,
        progress: DiscoveryProgress,
        view: ActiveStageView,
        *,
        prefix: str = "",
        revealed: bool = False,
    ) -> None:
        ack = prefix or (
            "抓住了关键症结！"
            if view.stage == Stage.MOTIVATION
            else "命题的条件与结论表述准确！"
            if view.stage == Stage.FORMULATION
            else "这一步证明推导成立！"
        )
        updated_revealed = progress.revealed or revealed

        if view.stage == Stage.MOTIVATION:
            next_prog = replace(
                progress,
                stage=Stage.FORMULATION,
                milestone=0,
                hint=0,
                revealed=updated_revealed,
            )
            intro, question = format_stage_entry(plan, next_prog)
            self._say(
                conversation,
                f"{ack}\n\n{intro}",
                question=question,
                progress=next_prog,
            )
            return

        if view.stage == Stage.FORMULATION:
            next_prog = replace(
                progress,
                stage=Stage.PROOF,
                milestone=0,
                hint=0,
                revealed=updated_revealed,
            )
            intro, question = format_stage_entry(plan, next_prog)
            self._say(
                conversation,
                f"{ack}\n\n{intro}",
                question=question,
                progress=next_prog,
            )
            return

        # Stage.PROOF
        if view.milestone_index + 1 < view.total_milestones:
            next_prog = replace(
                progress,
                milestone=view.milestone_index + 1,
                hint=0,
                revealed=updated_revealed,
            )
            intro, question = format_stage_entry(plan, next_prog)
            self._say(
                conversation,
                f"{ack}\n\n{intro}",
                question=question,
                progress=next_prog,
            )
            return

        # Completed all 3 stages of this unit -> write back learning record!
        completed_unit_prog = replace(progress, revealed=updated_revealed)
        self._record_unit_mastery(view.unit, completed_unit_prog)

        next_unit_idx = view.unit_index + 1
        next_prog = DiscoveryProgress(
            unit=next_unit_idx,
            stage=Stage.MOTIVATION,
            milestone=0,
            hint=0,
            hints_used=0,
            revealed=False,
            paused=False,
        )
        if next_unit_idx < len(plan.units):
            next_unit = plan.units[next_unit_idx]
            brief_note = (
                "\n（学情记录显示你已熟练掌握该单元关联方法，可快速验证或点击「跳过本单元」．）"
                if next_unit.brief
                else ""
            )
            intro, question = format_stage_entry(plan, next_prog)
            self._say(
                conversation,
                f"{ack}已完成单元「{view.unit.topic}」并更新学情记录．{brief_note}\n\n{intro}",
                question=question,
                progress=next_prog,
            )
        else:
            self._say(
                conversation,
                f"{ack}已完成单元「{view.unit.topic}」并更新学情记录．\n\n本课全部核心概念与定理的自主探索已完成．",
                progress=next_prog,
            )

    def _run_isolated_socratic_tutor(
        self,
        conversation: Conversation,
        messages: list[dict],
        instruction: str,
        *,
        extra_system: str = "",
        steer: bool = False,
    ) -> str | None:
        """Run ``teaching`` tutor WITHOUT mounting ``plan.json``/``note_knowledge.md``
        so unreached theorem statements and proofs remain physically isolated."""
        with TemporaryDirectory(prefix="skipper-socratic-") as root:
            directory = Path(root)
            files: dict[str, Path] = {}
            history = _recent_history(messages)
            if history:
                h_path = directory / HISTORY_NAME
                h_path.write_text(history, "utf-8")
                files[HISTORY_NAME] = h_path
            workspace = FileWorkspace(files, readonly=tuple(files))
            system = SOCRATIC_STAGE_PROMPT
            if extra_system:
                system = f"{system}\n\n{extra_system}"
            with self._session(
                conversation, workspace, role=KIND, system=system, steer=steer
            ) as run:
                result = self._run(conversation, run, instruction)
        if run.interrupted:
            return None
        if result.error:
            raise RuntimeError(result.error)
        reply = result.final_message.strip()
        if not reply:
            raise RuntimeError("未收到教学回答．请重新发送．")
        body, question = split_question(reply)
        return body or question

    def _free_tutor(
        self,
        conversation: Conversation,
        messages: list[dict],
        instruction: str,
        *,
        preserve_question: TeachingTurn | None = None,
        steer: bool = True,
    ) -> None:
        sid = conversation.context["session_id"]
        with TemporaryDirectory(prefix="skipper-teaching-") as root:
            directory = Path(root)
            plan_md = conversation.directory / PLAN_MD_NAME
            workspace = self._source_workspace(
                sid, directory, include_plan=plan_md
            )
            history = _recent_history(messages)
            if history:
                path = directory / HISTORY_NAME
                path.write_text(history, "utf-8")
                workspace.register(HISTORY_NAME, path, readonly=True)
            with self._session(
                conversation, workspace, role=KIND, system=TUTOR_PROMPT, steer=steer
            ) as run:
                result = self._run(conversation, run, instruction)
        if run.interrupted:
            return
        if result.error:
            raise RuntimeError(result.error)
        reply = result.final_message.strip()
        if not reply:
            raise RuntimeError("未收到教学回答．请重新发送．")
        body, question = split_question(reply)
        if preserve_question is not None:
            self._say(
                conversation,
                body or question,
                question=preserve_question.question,
                prerequisite=preserve_question.prerequisite,
                prerequisite_topic=preserve_question.prerequisite_topic,
                progress=preserve_question.progress,
                show_question=False,
            )
        else:
            self._say(
                conversation,
                body,
                question=question,
                progress=TeachingTurn.from_messages(conversation.messages()).progress,
            )

    # ------------------------------------------------------------------
    # Interactive sidebar actions
    # ------------------------------------------------------------------
    def _action(self, action: TeachingAction, payload: dict) -> dict:
        return self._submit(payload, partial(self._teach, action, payload.get("turn")))

    def _teach(
        self, action: TeachingAction, expected: object, conversation: Conversation
    ) -> None:
        plan = self._require_plan(conversation)
        messages = conversation.messages()
        turn = TeachingTurn.from_messages(messages)
        if expected != turn.index:
            raise ValueError("教学对话已有更新．请重新选择操作．")

        progress = turn.progress or DiscoveryProgress()
        active = resolve_stage_view(plan, turn.progress)

        if action == TeachingAction.PRACTICE and active is None:
            resumed = (
                replace(progress, paused=False)
                if progress.unit < len(plan.units)
                else DiscoveryProgress()
            )
            intro, question = format_stage_entry(plan, resumed)
            self._say(conversation, intro, question=question, progress=resumed)
            return

        if action == TeachingAction.PAUSE and active is not None:
            self._say(
                conversation,
                "已暂停自主探索．你现在可以自由提问交流，随时点击「继续探索」回到当前阶段．",
                progress=replace(progress, paused=True),
            )
            return

        if action == TeachingAction.SKIP and active is not None:
            next_idx = active.unit_index + 1
            skipped_prog = DiscoveryProgress(unit=next_idx)
            if next_idx < len(plan.units):
                intro, question = format_stage_entry(plan, skipped_prog)
                self._say(
                    conversation,
                    f"已跳过单元「{active.unit.topic}」．\n\n{intro}",
                    question=question,
                    progress=skipped_prog,
                )
            else:
                self._say(
                    conversation,
                    f"已跳过单元「{active.unit.topic}」．\n\n本课全部核心概念与定理的自主探索已完成．",
                    progress=skipped_prog,
                )
            return

        if action == TeachingAction.PREREQUISITE and not turn.prerequisite:
            prereq_candidates = (
                active.unit.prerequisites if active is not None else ()
            )
            context_desc = (
                f"当前探索单元：{active.unit.topic}\n候选前置概念：{'、'.join(prereq_candidates) or '由当前问题推断'}\n当前问题：{active.prompt_question}"
                if active is not None
                else f"当前问题：{turn.question or plan.title}"
            )
            raw = self._run_isolated_socratic_tutor(
                conversation,
                messages,
                f"{PREREQUISITE_PROMPT}\n\n{context_desc}",
                steer=False,
            )
            if raw is None:
                return
            prereq_topic = prereq_candidates[0] if prereq_candidates else plan.title
            prereq_q = raw
            if raw.lstrip().startswith("{"):
                try:
                    parsed_p = json.loads(raw)
                    if isinstance(parsed_p, dict):
                        prereq_topic = str(
                            parsed_p.get("topic") or prereq_topic
                        ).strip()
                        prereq_q = str(parsed_p.get("question") or raw).strip()
                except ValueError:
                    pass
            self._say(
                conversation,
                f"**前置知识检查（{prereq_topic}）**",
                question=prereq_q,
                prerequisite=True,
                prerequisite_topic=prereq_topic,
                progress=turn.progress,
            )
            return

        if turn.question and action in (TeachingAction.HINT, TeachingAction.EXPLAIN):
            if active is not None and not turn.prerequisite:
                if action == TeachingAction.EXPLAIN:
                    reveal_prefix = (
                        f"**揭晓当前阶段要点**\n\n{active.reference}"
                    )
                    self._advance_stage(
                        conversation,
                        plan,
                        progress,
                        active,
                        prefix=reveal_prefix,
                        revealed=True,
                    )
                elif progress.hint < len(active.hints):
                    next_prog = replace(
                        progress,
                        hint=progress.hint + 1,
                        hints_used=progress.hints_used + 1,
                    )
                    self._say(
                        conversation,
                        f"提示 {progress.hint + 1}/{len(active.hints)}：{active.hints[progress.hint]}",
                        question=active.prompt_question,
                        progress=next_prog,
                        show_question=False,
                    )
                else:
                    self._say(
                        conversation,
                        "本阶段预设提示已全部给出．你可以继续结合反例尝试，或选择「揭晓当前步」．",
                        question=active.prompt_question,
                        progress=progress,
                        show_question=False,
                    )
                return

            direction = (
                "给出一个苏格拉底式启发提示，绝对不直接给出答案．"
                if action == TeachingAction.HINT
                else "直接讲解这道题的关键依据与完整推导．"
            )
            self._free_tutor(
                conversation,
                messages,
                f"{direction}\n题目：{turn.question}",
                preserve_question=turn if action == TeachingAction.HINT else None,
                steer=False,
            )
            return

        raise ValueError("当前对话状态没有可执行的题目操作．")

    def _say(
        self,
        conversation: Conversation,
        text: str,
        *,
        question: str = "",
        prerequisite: bool = False,
        prerequisite_topic: str = "",
        progress: DiscoveryProgress | None = None,
        show_question: bool = True,
    ) -> None:
        data: dict[str, Any] = {}
        if question:
            data["question"] = question
        if prerequisite:
            data["prerequisite"] = True
        if prerequisite_topic:
            data["prerequisite_topic"] = prerequisite_topic
        if progress is not None:
            data["discovery"] = progress.to_dict()
        self.conversations.append(
            conversation.id,
            "assistant",
            "\n\n".join(filter(None, (text, question if show_question else ""))),
            data=data,
        )
