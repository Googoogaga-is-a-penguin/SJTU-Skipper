"""Interactive teaching plugin: plan file + guided conversation + review."""

from __future__ import annotations

import difflib
import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Mapping

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.agent_types import AgentEventType, AgentToolName, IpcMethod
from core.navigation import current_navigation
from core.plugin import Plugin, PluginContext
from core.settings_spec import SettingsSpec, SettingType
from core.ui import BlockType, FormInputType, Side, render_markdown

from .guide import (
    COVERAGE_SYSTEM,
    PLAN_INSTRUCTIONS,
    PLAN_SCHEMA,
    Plan,
    Step,
    TUTOR_SYSTEM,
    Unit,
    assess_messages,
    decide,
    diagnostic_prompt,
    diagnostics_messages,
    parse_assessment,
    parse_diagnostics,
    parse_missing,
    parse_plan,
    render_plan_markdown,
    step_context,
    tutor_messages,
)
from .prompts import REVIEW_PROMPT, SYSTEM_PROMPT

LOG = logging.getLogger("lecture_agent.plugin.teaching")
PAGE_ID = "teaching:main"
TAB_ID = "teaching-page"
SETTINGS_ITEM = "teaching.settings"
PAGE_ITEM = "teaching.page"
TOOLS = [AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB, AgentToolName.EDIT, AgentToolName.WRITE]


def _values(payload):
    nested = payload.get("values")
    return nested if isinstance(nested, Mapping) else payload


def _text(payload, *names):
    values = _values(payload)
    for name in names:
        if values.get(name) is not None:
            return str(values.get(name)).strip()
    return ""



def _best_learning_row(rows, method):
    """Pick the stored row that most plausibly names *method*."""

    method = str(method or "").strip()
    if not method:
        return None
    for row in rows or []:
        keywords = [str(word) for word in row.get("keywords") or []]
        if method in keywords or any(method in word or word in method for word in keywords):
            return row
    return None


class TeachingPlugin(Plugin):
    id = "teaching"
    requires = ("settings", "agent", "reader")
    optional_requires = ("notes", "conversation", "preference", "llm", "learning")
    provides = ("teaching",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.agent = ctx.require("agent")
        self.reader = ctx.require("reader")
        self._delete_pending: set[str] = set()
        ctx.llm.register_role(self.id, "teaching", "交互式教学")
        ctx.llm.register_role(self.id, "teaching_plan", "教案生成")
        ctx.llm.register_role(self.id, "teaching_tutor", "教学对话")
        ctx.llm.register_role(self.id, "teaching_review", "教案审阅")
        ctx.llm.register_role(self.id, "teaching_assess", "学情评估")
        self.settings.register(
            SettingsSpec(
                key="teaching.materials", label="教学材料", type=SettingType.SELECT, default="both",
                options=(("notes", "笔记"), ("transcript", "原始转写"), ("both", "都读入")),
                group="交互式教学", description="读入笔记、课程原始转写，或都读入。",
            ),
            plugin_id=self.id,
        )
        self.settings.register(
            SettingsSpec(key="teaching.ask_learning_state", label="允许教案 agent 主动问学情", type=SettingType.BOOL, default=True, group="交互式教学", hidden=True),
            plugin_id=self.id,
        )
        self.settings.register(
            SettingsSpec(key="teaching.include_previous_notes", label="读取这门课之前的笔记", type=SettingType.BOOL, default=True, group="交互式教学", hidden=True),
            plugin_id=self.id,
        )
        for key, label, default in (
            ("teaching.system_prompt", "教学系统提示词", SYSTEM_PROMPT),
            ("teaching.plan_prompt", "教案生成提示词", PLAN_INSTRUCTIONS),
            ("teaching.tutor_prompt", "教学对话提示词", TUTOR_SYSTEM),
            ("teaching.review_prompt", "课代表审阅提示词", REVIEW_PROMPT),
        ):
            self.settings.register(
                SettingsSpec(key=key, label=label, type=SettingType.TEXT, default=default, group="交互式教学", section="提示词"),
                plugin_id=self.id,
            )
        self.settings.register(
            SettingsSpec(
                key="teaching.review_rounds", label="教案审阅轮数", type=SettingType.INT, default=1,
                group="交互式教学", description="(审阅-重写) 轮数；0 表示不审阅。",
            ),
            plugin_id=self.id,
        )
        agent_service = ctx.service("agent")
        if (
            agent_service is not None
            and getattr(agent_service, "supports_callbacks", lambda: False)()
        ):
            try:
                agent_service.register_extension(
                    self.id,
                    AgentExtension(
                        id="teaching-tools",
                        roles=("teaching",),
                        tools=(
                            AgentExtensionTool(
                                name="plan_message_reviewer",
                                label="给课代表留言",
                                description=(
                                    "给教案审阅的课代表留一条说明（例如你为什么不改某处）。"
                                    "留言会在下一次审阅时提供给它。"
                                ),
                                parameters={
                                    "type": "object",
                                    "properties": {"message": {"type": "string", "minLength": 1}},
                                    "required": ["message"],
                                    "additionalProperties": False,
                                },
                                handler=self._reviewer_message,
                            ),
                        ),
                    ),
                )
            except Exception:  # noqa: BLE001
                LOG.warning("teaching tools registration failed", exc_info=True)
        for action, handler in (
            ("teaching.open", self._open),
            ("teaching.start", self._start),
            ("teaching.send", self._send),
            ("teaching.hint", self._hint),
            ("teaching.reveal", self._reveal),
            ("teaching.open_plan", self._open_plan),
            ("teaching.delete_plan", self._delete_plan),
            ("teaching.save_settings", self._save_settings),
        ):
            ctx.ui.register_action(action, handler, plugin_id=self.id)
        conversation_service = ctx.service("conversation")
        if conversation_service is not None:
            conversation_service.register_provider("teaching", self._conversation_send, None, self._conversation_composer)
        ctx.ui.add_page(PAGE_ID, "交互式教学", render=self._render_page, order=8, plugin_id=self.id)
        ctx.ui.register_page_factory(f"{PAGE_ID}:", self._ensure_page, plugin_id=self.id)
        ctx.ui.add_tab(Side.RIGHT, TAB_ID, "教学", order=21, plugin_id=self.id)
        ctx.ui.add_toolbox_item(
            TAB_ID, PAGE_ITEM, "", render=self._render_entry, order=0, plugin_id=self.id
        )
        ctx.ui.add_toolbox_item(
            TAB_ID, SETTINGS_ITEM, "", render=self._render_settings, order=1, plugin_id=self.id
        )

    def teardown(self) -> None:
        ctx = getattr(self, "ctx", None)
        if ctx is None:
            return
        self._delete_pending.clear()
        try:
            ctx.service("agent").unregister_extensions(self.id)
        except Exception:  # noqa: BLE001
            pass
        try:
            service = ctx.service("conversation")
            if service is not None:
                service.unregister_provider("teaching")
        except Exception:  # noqa: BLE001
            pass
        for action in ("open", "start", "send", "hint", "reveal", "open_plan", "delete_plan", "save_settings"):
            try:
                ctx.ui.unregister_action(f"teaching.{action}")
            except Exception:  # noqa: BLE001
                pass
        for tab in (TAB_ID, "teaching"):
            try:
                ctx.ui.remove_tab(tab)
            except Exception:  # noqa: BLE001
                pass
        try:
            ctx.ui.remove_page(PAGE_ID)
        except Exception:  # noqa: BLE001
            pass

    # -- paths/state ---------------------------------------------------
    def _sid(self) -> str:
        try:
            sid = str(current_navigation().class_id or "")
        except Exception:  # noqa: BLE001
            sid = ""
        return "" if sid == "boot" else sid

    def _dir(self, sid: str) -> Path:
        return self.ctx.data_dir / "sessions" / sid / "teaching"

    def _state(self, sid: str) -> dict[str, Any]:
        path = self._dir(sid) / "state.json"
        try:
            data = json.loads(path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_state(self, sid: str, state: dict[str, Any]) -> None:
        directory = self._dir(sid)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", "utf-8")

    def _append(self, sid: str, role: str, text: str) -> None:
        directory = self._dir(sid)
        directory.mkdir(parents=True, exist_ok=True)
        entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "role": role, "text": text}
        with (directory / "conversation.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _conversation(self, sid: str) -> list[dict[str, str]]:
        path = self._dir(sid) / "conversation.jsonl"
        rows = []
        if path.exists():
            for line in path.read_text("utf-8", errors="replace").splitlines():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return rows

    def _prompt(self, key: str, default: str) -> str:
        return str(self.settings.get(key, default) or default)

    def _tutor_messages(self, **kwargs: Any) -> list[dict[str, Any]]:
        kwargs.setdefault("system", self._prompt("teaching.tutor_prompt", TUTOR_SYSTEM))
        return tutor_messages(**kwargs)

    def _course_name(self, sid: str) -> str:
        try:
            raw = (self.ctx.data_dir / "sessions" / sid / "meta.json").read_text("utf-8")
            meta = json.loads(raw).get("meta") or {}
        except (OSError, json.JSONDecodeError):
            return ""
        return str(meta.get("course_name") or meta.get("course") or "")

    def _shared_system_prompt(self, sid: str, base: str) -> str:
        # Planning and review sessions must not inherit the tutor's
        # turn-level style rules; the tutor prompts live in ``guide``.
        return base

    def _ensure_session(self, sid: str) -> str:
        """Return a live teacher session id, reopening the saved conversation."""

        state = self._state(sid)
        session_id = str(state.get("session_id") or "")
        if session_id and self.agent.get_session(session_id) is not None:
            return session_id
        spec = state.get("spec") or {}
        if not session_id or not spec:
            return ""
        workspace = __import__("core.workspace", fromlist=["FileWorkspace"]).FileWorkspace(
            {name: Path(path) for name, path in (spec.get("files") or {}).items()},
            readonly=spec.get("readonly") or [],
        )
        try:
            self.agent.reopen(
                session_id,
                name=str(spec.get("name") or "交互式教学"),
                workspace=workspace,
                system_prompt=str(spec.get("system_prompt") or self._prompt("teaching.system_prompt", SYSTEM_PROMPT)),
                role=str(spec.get("role") or "teaching_plan"),
                tools=list(spec.get("tools") or [str(tool) for tool in TOOLS]),
                meta={},
            )
            return session_id
        except Exception as exc:  # noqa: BLE001
            # Runtime transcripts are not guaranteed to survive a restart.
            # Keep teaching usable by starting a fresh session with a compact
            # replay of the recent conversation instead of dead-ending.
            try:
                history = self._conversation(sid)[-12:]
                replay = "\n".join(
                    f"{'学生' if item.get('role') == 'user' else '助教'}: {item.get('text', '')}"
                    for item in history
                )
                fresh = self.agent.create_session(
                    name=str(spec.get("name") or "交互式教学"),
                    role=str(spec.get("role") or "teaching_plan"),
                    system_prompt=(
                        str(spec.get("system_prompt") or self._prompt("teaching.system_prompt", SYSTEM_PROMPT))
                        + ("\n\n## 重启前的对话（用于衔接）\n" + replay if replay else "")
                    ),
                    tools=list(spec.get("tools") or [str(tool) for tool in TOOLS]),
                    workspace=workspace,
                )
                state = self._state(sid)
                state["session_id"] = fresh.id
                self._save_state(sid, state)
                self._append(sid, "system", f"原会话无法恢复，已新建教学会话继续（原因：{exc}）")
                return fresh.id
            except Exception as second:  # noqa: BLE001
                self._append(sid, "system", f"教学会话恢复失败：{second}")
                return ""

    def _materials(self, sid: str) -> dict[str, Path]:
        source = self.ctx.data_dir / "sessions" / sid
        mode = str(self.settings.get("teaching.materials", "both") or "both")
        files: dict[str, Path] = {}
        if mode in ("notes", "both"):
            notes = source / "notes"
            if notes.is_dir():
                for path in sorted(notes.glob("note_*.md")):
                    files[f"notes_{path.name}"] = path
        if mode in ("transcript", "both"):
            transcript = source / "lecture_source.md"
            if transcript.exists():
                files["lecture_source.md"] = transcript
        if bool(self.settings.get("teaching.include_previous_notes", False)):
            notes_service = self.ctx.service("notes")
            previous = getattr(notes_service, "previous_notes", None)
            if callable(previous):
                for name, path in previous(sid).items():
                    files[name] = path
        return files

    # -- actions -------------------------------------------------------
    def _conversation_service(self):
        return self.ctx.service("conversation") if self.ctx is not None else None

    def _page_title(self, sid: str) -> str:
        meta = dict(current_navigation().class_meta or {}) if current_navigation().class_id == sid else {}
        if not meta:
            path = self.ctx.data_dir / "sessions" / sid / "meta.json"
            if path.exists():
                try:
                    meta = dict(json.loads(path.read_text("utf-8")).get("meta") or {})
                except (OSError, ValueError):
                    meta = {}
        name = str(meta.get("course_name") or meta.get("name") or "").strip()
        label = str(meta.get("class_label") or meta.get("label") or "").strip()
        suffix = f"{name} {label}".strip()
        return f"教学 · {suffix}" if suffix else "交互式教学"

    def _ensure_page(self, page_id: str) -> bool:
        prefix = f"{PAGE_ID}:"
        if not page_id.startswith(prefix):
            return False
        sid = page_id.removeprefix(prefix)
        if not sid:
            return False
        title = self._page_title(sid)
        if self.ctx.ui.has_page(page_id):
            self.ctx.ui.set_page_title(page_id, title)
            return True
        self.ctx.ui.add_page(
            page_id,
            title,
            render=lambda sid=sid: self._render_page(sid),
            order=8,
            plugin_id=self.id,
        )
        return True

    def _open(self, payload):
        sid = str((payload or {}).get("session_id") or "") or self._sid()
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        service = self._conversation_service()
        conversation_id = str(self._state(sid).get("conversation_id") or "")
        if service is not None and conversation_id and service.get(conversation_id) is not None:
            service.open(conversation_id)
            return {"ok": True, "open_page": f"conversation:{conversation_id}"}
        page_id = f"{PAGE_ID}:{sid}"
        self._ensure_page(page_id)
        self.ctx.ui.open_page(page_id)
        return {"ok": True, "open_page": page_id}

    def _save_settings(self, payload):
        values = _values(payload)
        if values.get("materials"):
            self.settings.set("teaching.materials", str(values.get("materials")))
        if "ask_learning_state" in values:
            self.settings.set("teaching.ask_learning_state", bool(values.get("ask_learning_state")))
        if "include_previous_notes" in values:
            self.settings.set("teaching.include_previous_notes", bool(values.get("include_previous_notes")))
        if values.get("review_rounds") is not None:
            try:
                self.settings.set("teaching.review_rounds", int(values.get("review_rounds")))
            except (TypeError, ValueError):
                return {"ok": False, "message": "审阅轮数需要整数"}
        for key in ("system_prompt", "plan_prompt", "tutor_prompt", "review_prompt"):
            text = str(values.get(key) or "").strip()
            if text:
                self.settings.set(f"teaching.{key}", text)
        return {"ok": True, "message": "已保存教学设置", "refresh": True}

    def _start(self, payload):
        sid = str((payload or {}).get("session_id") or "") or self._sid()
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        state = self._state(sid)
        if state.get("session_id") and self.agent.get_session(state["session_id"]) is not None:
            return {"ok": False, "message": "这节课已经在教学了"}
        if (
            state.get("phase") in ("teaching", "restate", "diagnostics", "done")
            and (self._dir(sid) / "plan.json").exists()
        ):
            return {
                "ok": False,
                "message": "这节课已有教案和进度；请进入对话继续，或先删除教案再重新生成",
            }
        directory = self._dir(sid)
        directory.mkdir(parents=True, exist_ok=True)
        plan_path = directory / "plan.md"
        plan_json = directory / "plan.json"
        if not plan_path.exists():
            plan_path.write_text("# 教案\n\n", "utf-8")
        if not plan_json.exists():
            plan_json.write_text("", "utf-8")
        materials = self._materials(sid)
        if not materials:
            return {"ok": False, "message": "没有可用的教学材料；请先生成笔记或检查转写"}
        system = self._prompt("teaching.system_prompt", SYSTEM_PROMPT)
        system = self._shared_system_prompt(sid, system)
        files_spec = {name: str(path) for name, path in materials.items()}
        files_spec["plan.md"] = str(plan_path)
        files_spec["plan.json"] = str(plan_json)
        spec = {
            "name": f"{sid} 交互式教学",
            "role": "teaching_plan",
            "system_prompt": system,
            "tools": [str(tool) for tool in TOOLS],
            "files": files_spec,
            "readonly": [name for name in materials],
            }
        state = {
            "phase": "preparing",
            "review_round": 0,
            "unit": 0,
            "step": 0,
            "hint": 0,
            "restate_round": 0,
            "spec": spec,
        }
        service = self._conversation_service()
        if service is not None:
            meta = {}
            try:
                raw = (self.ctx.data_dir / "sessions" / sid / "meta.json").read_text("utf-8")
                meta = (json.loads(raw).get("meta") or {})
            except (OSError, json.JSONDecodeError):
                meta = {}
            course = str(meta.get("course_name") or meta.get("course_id") or "未归属课程")
            session_title = str(meta.get("class_label") or meta.get("title") or sid)
            conversation_id = service.create(
                "teaching",
                f"{session_title} 交互式教学",
                {"session_id": sid, "session_title": session_title, "course": course, "path": str(plan_path)},
            )
            state["conversation_id"] = conversation_id
        self._save_state(sid, state)
        threading.Thread(target=self._prepare, args=(sid, materials, plan_path, system), name=f"teaching-{sid}", daemon=True).start()
        return {"ok": True, "refresh": True, "message": "正在准备教案…"}

    def _conversation_send(self, conversation_id: str, text: str, context: Mapping[str, Any]) -> None:
        sid = str(context.get("session_id") or self._sid())
        self._append(sid, "user", text)
        if str(self._state(sid).get("phase") or "") == "preparing":
            service = self._conversation_service()
            if service is not None:
                service.append(conversation_id, "system", "教案还在生成，请稍等片刻再回答。")
            return
        session_id = self._ensure_session(sid)
        if not session_id:
            service = self._conversation_service()
            if service is not None:
                service.append(conversation_id, "system", "教学会话已过期，请重新开始")
            return
        threading.Thread(target=self._conversation_turn, args=(sid, conversation_id, session_id, text), daemon=True).start()

    def _run_agent(self, sid: str, session_id: str, prompt: str):
        conversation_id = str(self._state(sid).get("conversation_id") or "")
        service = self._conversation_service()
        seen: set[str] = set()
        def on_event(event):
            if getattr(event, "type", None) != AgentEventType.EXECUTION:
                return
            block = (getattr(event, "data", None) or {}).get("block") or {}
            if str(block.get("kind") or "") != "tool":
                return
            if "completed" not in str(block.get("status") or ""):
                return
            block_id = str(block.get("id") or "")
            if not block_id or block_id in seen:
                return
            seen.add(block_id)
            name = str(block.get("name") or block.get("title") or "tool")
            line = f"调用工具 `{name}`"
            self._append(sid, "system", line)
            if service is not None and conversation_id:
                service.append(conversation_id, "system", line)

        result = self.agent.run(session_id, prompt, on_event=on_event)
        self._record_cost(sid, session_id, result)
        return result

    def _record_cost(self, sid: str, session_id: str, result, *, kind: str | None = None):
        """Charge one agent run to the class session's cost ledger."""

        ledger = self.ctx.service("cost") if self.ctx is not None else None
        if ledger is None or result is None:
            return
        role = ""
        model = ""
        info = self.agent.get_session(session_id)
        if info is not None:
            role = str(getattr(info, "role", "") or "")
            model = str(getattr(info, "model", "") or "")
        if kind is None:
            kind = (
                "teaching_tutor"
                if self._state(sid).get("phase") == "teaching"
                else "teaching_plan"
            )
        try:
            ledger.record(
                sid,
                kind,
                role=role,
                model=model,
                usage={
                    "input": result.input_tokens,
                    "cache_read": result.cache_read_tokens,
                    "cache_miss": result.cache_miss_tokens,
                    "output": result.output_tokens,
                },
                cost=float(getattr(result, "cost", 0.0) or 0.0),
            )
        except Exception:  # noqa: BLE001 - accounting must not break teaching
            LOG.warning("cost accounting failed", exc_info=True)

    def _conversation_turn(self, sid: str, conversation_id: str, session_id: str, text: str):
        try:
            phase = str(self._state(sid).get("phase") or "")
            if phase in ("teaching", "restate", "diagnostics"):
                self._guided_turn(sid, session_id, text)
                return
            result = self._run_agent(sid, session_id, text)
            answer = result.final_message or "（没有回答）"
        except Exception as exc:  # noqa: BLE001
            answer = f"（回答失败：{exc}）"
        self._append(sid, "assistant", answer)
        service = self._conversation_service()
        if service is not None:
            service.append(conversation_id, "assistant", answer)

    def _conversation_composer(self, conversation_id: str, context: Mapping[str, Any]):
        return [
            {"label": "提示一级", "action": "teaching.hint", "value": {}},
            {"label": "直接讲这一步", "action": "teaching.reveal", "value": {}},
        ]

    def _hint(self, payload):
        sid = self._sid()
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        threading.Thread(target=self._hint_turn, args=(sid,), daemon=True).start()
        return {"ok": True, "message": "正在给出提示…"}

    def _hint_turn(self, sid: str) -> None:
        session_id = self._ensure_session(sid)
        entry = self._entry(sid)
        if not session_id or entry is None:
            return
        plan, unit, step, hint = entry
        if hint >= len(step.hints):
            self._reveal_turn(sid)
            return
        level = hint
        message = self._tutor(
            sid,
            session_id,
            self._tutor_messages(action="hint", unit=unit, step=step, hint_level=level),
        )
        state = self._state(sid)
        state["hint"] = level + 1
        state["hinted"] = True
        self._save_state(sid, state)
        self._emit(sid, message)
        self.ctx.ui.refresh("teaching")

    def _reveal(self, payload):
        sid = self._sid()
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        threading.Thread(target=self._reveal_turn, args=(sid,), daemon=True).start()
        return {"ok": True, "message": "正在给出这一步的答案…"}

    def _reveal_turn(self, sid: str) -> None:
        session_id = self._ensure_session(sid)
        entry = self._entry(sid)
        if not session_id or entry is None:
            return
        plan, unit, step, hint = entry
        message = self._tutor(
            sid,
            session_id,
            self._tutor_messages(action="reveal", unit=unit, step=step, hint_level=hint),
        )
        self._emit(sid, message)
        self._advance(sid, session_id, plan, unit)
        self.ctx.ui.refresh("teaching")

    def _prepare(self, sid: str, materials: dict[str, Path], plan_path: Path, system: str):
        workspace_files = dict(materials)
        workspace_files["plan.md"] = plan_path
        workspace_files["plan.json"] = self._dir(sid) / "plan.json"
        readonly = list(materials)
        try:
            session = self.agent.create_session(
                name=f"{sid} 交互式教学",
                role="teaching_plan",
                system_prompt=system,
                tools=TOOLS,
                workspace=__import__("core.workspace", fromlist=["FileWorkspace"]).FileWorkspace(workspace_files, readonly=readonly),
            )
            self._save_state(sid, {**self._state(sid), "session_id": session.id, "phase": "preparing"})
            plan_prompt = self._prompt("teaching.plan_prompt", PLAN_INSTRUCTIONS)
            if "plan.json" not in plan_prompt:
                plan_prompt = (
                    plan_prompt.rstrip()
                    + "\n\n## plan.json schema\n"
                    + "请同时用 write 保存严格 JSON 格式的 plan.json（不要代码围栏），符合下面 schema：\n\n"
                    + PLAN_SCHEMA
                )
            self._run_agent(sid, session.id, plan_prompt)
            plan, error = self._ensure_plan(sid, session.id)
            if plan is None:
                raise RuntimeError(f"教案不合格：{error}")
            missing = self._coverage_check(sid, materials)
            if missing:
                self._append(sid, "system", f"教案覆盖检查发现 {len(missing)} 处遗漏，正在补充。")
                self._run_agent(
                    sid,
                    session.id,
                    "以下内容在材料里出现，但教案没有任何单元覆盖：\n"
                    + "\n".join(f"- {item}" for item in missing)
                    + "\n请把它们补进 plan.json（新增或扩展单元），保持严格 JSON，并更新 plan.md。",
                )
                plan, error = self._ensure_plan(sid, session.id)
                if plan is None:
                    raise RuntimeError(f"补全后的教案不合格：{error}")
            self._save_plan_markdown(sid, plan)
            self._append(sid, "system", "教案已生成（默认不展示，可点“查看教案”）。")
            self._review(sid, materials, plan_path, system, session.id)
            self._start_after_plan(sid, session.id, plan)
        except Exception as exc:  # noqa: BLE001
            LOG.exception("teaching prepare failed")
            error_text = f"准备失败：{exc}"
            self._append(sid, "system", error_text)
            self._save_state(sid, {**self._state(sid), "phase": "failed"})
            service = self._conversation_service()
            conversation_id = str(self._state(sid).get("conversation_id") or "")
            conversation = service.get(conversation_id) if service is not None else None
            if conversation is not None and not conversation.messages():
                service.delete(conversation_id)
            elif service is not None and conversation_id:
                service.append(conversation_id, "system", error_text)
        self.ctx.ui.refresh("teaching")

    # -- plan ----------------------------------------------------------
    def _plan_json_path(self, sid: str) -> Path:
        return self._dir(sid) / "plan.json"

    def _load_plan(self, sid: str) -> tuple[Plan | None, str]:
        try:
            text = self._plan_json_path(sid).read_text("utf-8")
        except OSError:
            return None, "plan.json 不存在"
        return parse_plan(text)

    def _ensure_plan(self, sid: str, session_id: str) -> tuple[Plan | None, str]:
        plan, error = self._load_plan(sid)
        attempts = 0
        while plan is None and attempts < 2:
            attempts += 1
            self._run_agent(
                sid,
                session_id,
                "plan.json 不合格："
                + error
                + "。请按 schema 修正并用 write 重新保存 plan.json（严格 JSON，不要代码围栏），不要输出其他内容。\n\n## plan.json schema\n"
                + PLAN_SCHEMA,
            )
            plan, error = self._load_plan(sid)
        return plan, error

    def _coverage_check(self, sid: str, materials: dict[str, Path]) -> list[str]:
        """One cheap pass: list material blocks that no unit covers."""

        files = dict(materials)
        plan_json = self._plan_json_path(sid)
        if plan_json.exists():
            files["plan.json"] = plan_json
        reviewer = self.agent.create_session(
            name=f"{sid} 教案覆盖检查",
            role="teaching_review",
            system_prompt=COVERAGE_SYSTEM,
            tools=[AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB],
            workspace=__import__("core.workspace", fromlist=["FileWorkspace"]).FileWorkspace(
                files, readonly=list(files)
            ),
        )
        try:
            result = self.agent.run(
                reviewer.id,
                "请通读材料并核对 plan.json 的单元覆盖，只输出 missing JSON。",
            )
            self._record_cost(sid, reviewer.id, result, kind="teaching_review")
            return parse_missing(result.final_message or "")
        finally:
            try:
                self.agent.close(reviewer.id)
            except Exception:  # noqa: BLE001
                pass

    def _save_plan_markdown(self, sid: str, plan: Plan) -> None:
        path = self._dir(sid) / "plan.md"
        try:
            path.write_text(render_plan_markdown(plan), "utf-8")
        except OSError:
            LOG.warning("failed to write plan.md", exc_info=True)

    def _current_plan(self, sid: str) -> Plan | None:
        plan, _error = self._load_plan(sid)
        return plan

    # -- diagnostics ---------------------------------------------------
    def _learning_levels(self, plan: Plan) -> dict[str, str]:
        """Return the recorded level for every method the plan depends on."""

        learning = self.ctx.service("learning") if self.ctx is not None else None
        levels: dict[str, str] = {}
        seen: set[str] = set()
        for unit in plan.units:
            for prerequisite in unit.prerequisites:
                method = str(prerequisite.get("method") or "").strip()
                if not method or method in seen:
                    continue
                seen.add(method)
                level = ""
                if learning is not None:
                    try:
                        rows = learning.search([method], limit=5)
                    except Exception:  # noqa: BLE001
                        rows = []
                    row = _best_learning_row(rows, method)
                    if row is not None:
                        level = str(row.get("value") or "")
                levels[method] = level or "unknown"
        return levels

    def _diagnostics(self, plan: Plan, levels: dict[str, str]) -> list[dict[str, str]]:
        items: list[dict[str, str]] = []
        seen: set[str] = set()
        for unit in plan.units:
            if unit.kind != "guided":
                continue
            for prerequisite in unit.prerequisites:
                method = str(prerequisite.get("method") or "").strip()
                if not method or method in seen:
                    continue
                seen.add(method)
                if levels.get(method) in ("proficient", "preferred"):
                    continue
                question = str(prerequisite.get("question") or "").strip()
                if not question:
                    continue
                items.append(
                    {
                        "method": method,
                        "question": question,
                        "expect": str(prerequisite.get("expect") or ""),
                    }
                )
                if len(items) >= 3:
                    return items
        return items

    def _start_after_plan(self, sid: str, session_id: str, plan: Plan) -> None:
        levels = self._learning_levels(plan)
        state = self._state(sid)
        state["levels"] = levels
        self._save_state(sid, state)
        if not bool(self.settings.get("teaching.ask_learning_state", True)):
            self._begin_teaching(sid, session_id, plan)
            return
        items = self._diagnostics(plan, levels)
        if not items:
            self._begin_teaching(sid, session_id, plan)
            return
        self._ask_diagnostics(sid, session_id, items)

    def _ask_diagnostics(self, sid: str, session_id: str, items: list[dict[str, str]]) -> None:
        message = diagnostic_prompt(items)
        self._append(sid, "assistant", message)
        service = self._conversation_service()
        conversation_id = str(self._state(sid).get("conversation_id") or "")
        if service is not None and conversation_id:
            service.append(conversation_id, "assistant", message)
        state = self._state(sid)
        state.update(phase="diagnostics", diagnostics=items)
        self._save_state(sid, state)

    def _evaluate_diagnostics(self, sid: str, session_id: str, reply: str) -> None:
        state = self._state(sid)
        items = list(state.get("diagnostics") or [])
        scores = self._diagnose(sid, items, reply)
        learning = self.ctx.service("learning") if self.ctx is not None else None
        levels = dict(state.get("levels") or {})
        if learning is not None:
            for item, row in zip(items, scores):
                value = {2: "understand", 1: "impression", 0: "unknown"}.get(
                    int(row.get("score") or 0), "impression"
                )
                try:
                    existing = learning.search([item["method"]], limit=3)
                    row = _best_learning_row(existing, item["method"])
                    if row is not None:
                        learning.upsert(
                            [item["method"]],
                            value,
                            mode="replace",
                            entry_id=row.get("id"),
                        )
                    else:
                        learning.upsert([item["method"]], value)
                except Exception:  # noqa: BLE001
                    LOG.warning("failed to record diagnostic result", exc_info=True)
                levels[item["method"]] = value
        state = self._state(sid)
        state["levels"] = levels
        state.pop("diagnostics", None)
        self._save_state(sid, state)
        plan = self._current_plan(sid)
        if plan is None:
            self._fail(sid, "教案丢失，无法继续教学")
            return
        self._begin_teaching(sid, session_id, plan)

    # -- guided turns --------------------------------------------------
    def _begin_teaching(self, sid: str, session_id: str, plan: Plan) -> None:
        state = self._state(sid)
        state.update(phase="teaching", unit=0, step=0, hint=0, restate_round=0)
        self._save_state(sid, state)
        self._begin_unit(sid, session_id, plan, 0)

    def _begin_unit(self, sid: str, session_id: str, plan: Plan, index: int) -> None:
        if index >= len(plan.units):
            self._finish_teaching(sid, session_id, plan)
            return
        unit = plan.units[index]
        state = self._state(sid)
        state.update(unit=index, step=0, hint=0, restate_round=0, hinted=False)
        self._save_state(sid, state)
        if unit.kind == "skip":
            self._append(sid, "system", f"跳过「{unit.title}」：{unit.reason}")
            self._begin_unit(sid, session_id, plan, index + 1)
            return
        if unit.kind == "brief":
            message = self._tutor(
                sid,
                session_id,
                self._tutor_messages(action="brief", unit=unit, step=None, hint_level=0),
            )
            self._emit(sid, message)
            self._begin_unit(sid, session_id, plan, index + 1)
            return
        self._ask_current_step(sid, session_id, plan, unit, 0, 0)

    def _ask_current_step(
        self,
        sid: str,
        session_id: str,
        plan: Plan,
        unit: Unit,
        step_index: int,
        hint_level: int,
    ) -> None:
        if step_index >= len(unit.steps):
            if unit.restate:
                state = self._state(sid)
                state.update(phase="restate", step=step_index, hint=0, restate_round=0)
                self._save_state(sid, state)
                message = self._tutor(
                    sid,
                    session_id,
                    self._tutor_messages(action="restate", unit=unit, step=None, hint_level=0),
                )
                self._emit(sid, message)
                return
            self._complete_unit(sid, session_id, plan, unit)
            return
        step = unit.steps[step_index]
        message = self._tutor(
            sid,
            session_id,
            self._tutor_messages(
                action="ask",
                unit=unit,
                step=step,
                hint_level=hint_level,
                extra=self._unit_extra(sid, unit),
            ),
        )
        self._emit(sid, message)
        state = self._state(sid)
        state.update(phase="teaching", hint=hint_level)
        self._save_state(sid, state)

    def _unit_extra(self, sid: str, unit: Unit) -> dict[str, Any]:
        levels = self._state(sid).get("levels") or {}
        known = []
        unknown = []
        for prerequisite in unit.prerequisites:
            method = str(prerequisite.get("method") or "")
            branch = "known" if levels.get(method) in ("proficient", "preferred") else "unknown"
            target = known if branch == "known" else unknown
            target.append((method, prerequisite.get("branches", {}).get(branch, "")))
        extra: dict[str, Any] = {}
        if known:
            extra["known"] = known
        if unknown:
            extra["unknown"] = unknown
        return extra

    def _complete_unit(self, sid: str, session_id: str, plan: Plan, unit: Unit) -> None:
        self._record_mastery(sid, unit)
        state = self._state(sid)
        state["phase"] = "teaching"
        self._save_state(sid, state)
        self._begin_unit(sid, session_id, plan, int(state.get("unit") or 0) + 1)

    def _finish_teaching(self, sid: str, session_id: str, plan: Plan) -> None:
        state = self._state(sid)
        state.update(phase="done")
        self._save_state(sid, state)
        last = plan.units[-1] if plan.units else None
        unit = last or Unit(id="done", title="结束")
        message = self._tutor(
            sid,
            session_id,
            self._tutor_messages(action="done", unit=unit, step=None, hint_level=0),
        )
        self._emit(sid, message)

    def _record_mastery(self, sid: str, unit: Unit) -> None:
        """Only upgrade mastery with evidence from the just-finished unit."""

        learning = self.ctx.service("learning") if self.ctx is not None else None
        state = self._state(sid)
        hints_used = 1 if state.get("hinted") else 0
        if learning is None or not unit.prerequisites:
            return
        value = "understand" if hints_used <= 0 else "impression"
        for prerequisite in unit.prerequisites:
            method = str(prerequisite.get("method") or "").strip()
            if not method:
                continue
            try:
                rows = learning.search([method], limit=3)
                row = _best_learning_row(rows, method)
                if row is not None and str(row.get("value")) in ("proficient", "preferred"):
                    continue
                if row is not None:
                    learning.upsert(
                        [method], value, mode="replace", entry_id=row.get("id")
                    )
                else:
                    learning.upsert([method], value)
            except Exception:  # noqa: BLE001
                LOG.warning("failed to record mastery", exc_info=True)

    def _entry(self, sid: str) -> tuple[Plan, Unit, Step, int] | None:
        state = self._state(sid)
        plan = self._current_plan(sid)
        if plan is None:
            return None
        try:
            unit = plan.units[int(state.get("unit") or 0)]
        except (IndexError, ValueError):
            return None
        if unit.kind != "guided":
            return None
        step_index = int(state.get("step") or 0)
        if step_index >= len(unit.steps):
            return None
        return plan, unit, unit.steps[step_index], int(state.get("hint") or 0)

    def _guided_turn(self, sid: str, session_id: str, text: str) -> str:
        state = self._state(sid)
        phase = str(state.get("phase") or "")
        if phase == "diagnostics":
            self._evaluate_diagnostics(sid, session_id, text)
            return ""
        plan = self._current_plan(sid)
        if plan is None:
            self._emit(sid, "教案丢失了，请重新开始教学。")
            return ""
        if phase == "restate":
            return self._restate_turn(sid, session_id, plan, text)
        entry = self._entry(sid)
        if entry is None:
            self._emit(sid, "当前教案没有可继续的步骤，请查看教案或重新开始。")
            return ""
        _plan, unit, step, hint = entry
        assessment = self._assess(sid, session_id, unit, step, hint, text)
        action = decide(step, hint, assessment)
        state = self._state(sid)
        if action.kind in ("probe", "hint", "correct", "steer"):
            if action.kind == "hint":
                state["hint"] = action.hint_level + 1
                state["hinted"] = True
            self._save_state(sid, state)
            message = self._tutor(
                sid,
                session_id,
                self._tutor_messages(
                    action=action.kind,
                    unit=unit,
                    step=step,
                    hint_level=action.hint_level,
                    extra={"misconception": action.misconception, "student": text, **self._unit_extra(sid, unit)},
                ),
            )
            self._emit(sid, message)
            return ""
        if action.kind == "skip_unit":
            state["step"] = 0
            state["hint"] = 0
            self._save_state(sid, state)
            self._append(sid, "system", f"按学生要求跳过「{unit.title}」")
            self._begin_unit(sid, session_id, plan, int(state.get("unit") or 0) + 1)
            return ""
        if action.kind == "reveal":
            state["hinted"] = True
            message = self._tutor(
                sid,
                session_id,
                self._tutor_messages(
                    action="reveal",
                    unit=unit,
                    step=step,
                    hint_level=hint,
                    extra={"student": text},
                ),
            )
            self._emit(sid, message)
            self._advance(sid, session_id, plan, unit)
            return ""
        # advance
        next_index = int(state.get("step") or 0) + 1
        next_step = unit.steps[next_index] if next_index < len(unit.steps) else None
        message = self._tutor(
            sid,
            session_id,
            self._tutor_messages(
                action="advance",
                unit=unit,
                step=step,
                hint_level=hint,
                next_step=next_step,
                extra={"student": text, **self._unit_extra(sid, unit)},
            ),
        )
        state["step"] = next_index
        state["hint"] = 0
        self._save_state(sid, state)
        self._emit(sid, message)
        if next_step is None:
            self._advance(sid, session_id, plan, unit)
        return ""

    def _restate_turn(self, sid: str, session_id: str, plan: Plan, text: str) -> str:
        state = self._state(sid)
        unit = plan.units[int(state.get("unit") or 0)]
        assessment = self._assess_restate(sid, session_id, unit, text)
        if assessment.verdict == "correct":
            message = self._tutor(
                sid,
                session_id,
                self._tutor_messages(
                    action="restate_done", unit=unit, step=None, hint_level=0
                ),
            )
            self._emit(sid, message)
            self._complete_unit(sid, session_id, plan, unit)
            return ""
        round_number = int(state.get("restate_round") or 0) + 1
        state["restate_round"] = round_number
        self._save_state(sid, state)
        if round_number >= 3:
            message = self._tutor(
                sid,
                session_id,
                self._tutor_messages(action="restate_done", unit=unit, step=None, hint_level=0),
            )
            self._emit(sid, message)
            self._complete_unit(sid, session_id, plan, unit)
            return ""
        hint = "再想想这个单元最关键的一步是什么，用自己的话说明为什么它成立。"
        self._emit(sid, f"还可以再完整一点。{hint}")
        return ""

    def _advance(self, sid: str, session_id: str, plan: Plan, unit: Unit) -> None:
        state = self._state(sid)
        next_index = int(state.get("step") or 0) + 1
        if next_index < len(unit.steps):
            state["step"] = next_index
            state["hint"] = 0
            self._save_state(sid, state)
            self._ask_current_step(sid, session_id, plan, unit, next_index, 0)
            return
        if unit.restate:
            state["step"] = next_index
            self._save_state(sid, state)
            self._ask_current_step(sid, session_id, plan, unit, next_index, 0)
            return
        self._complete_unit(sid, session_id, plan, unit)

    # -- model calls ---------------------------------------------------
    def _one_shot(
        self,
        sid: str,
        *,
        name: str,
        role: str,
        system: str,
        prompt: str,
        kind: str = "teaching_tutor",
    ) -> str:
        session = self.agent.create_session(
            name=name,
            role=role,
            system_prompt=system,
            tools=[],
            workspace=__import__("core.workspace", fromlist=["FileWorkspace"]).FileWorkspace({}),
        )
        try:
            result = self.agent.run(session.id, prompt)
            self._record_cost(sid, session.id, result, kind=kind)
            return result.final_message or ""
        finally:
            try:
                self.agent.close(session.id)
            except Exception:  # noqa: BLE001
                pass

    def _recent(self, sid: str, limit: int = 6) -> list[dict[str, str]]:
        return [
            {"role": str(item.get("role")), "text": str(item.get("text", ""))}
            for item in self._conversation(sid)[-limit:]
            if item.get("role") in ("user", "assistant")
        ]

    def _assess(
        self,
        sid: str,
        session_id: str,
        unit: Unit,
        step: Step,
        hint: int,
        text: str,
    ) -> Any:
        from .guide import assess_messages, parse_assessment

        recent = [
            item
            for item in self._recent(sid)
            if not (item.get("role") == "user" and item.get("text") == text)
        ]
        messages = assess_messages(step_context(step, hint), text, recent=recent)
        raw = self._generate(
            sid,
            role="teaching_assess",
            system=messages[0]["content"],
            prompt=messages[1]["content"],
        )
        return parse_assessment(raw)

    def _assess_restate(self, sid: str, session_id: str, unit: Unit, text: str) -> Any:
        from .guide import Assessment

        context = {
            "question": unit.restate,
            "expect": unit.goal,
            "criteria": "用自己的话说清本单元的核心思路，不要求术语精确",
            "misconceptions": [],
            "hints": [],
            "hint_level": 0,
        }
        from .guide import assess_messages, parse_assessment

        messages = assess_messages(context, text, recent=self._recent(sid))
        raw = self._generate(
            sid,
            role="teaching_assess",
            system=messages[0]["content"],
            prompt=messages[1]["content"],
        )
        return parse_assessment(raw)

    def _diagnose(self, sid: str, items: list[dict[str, str]], reply: str) -> list[dict[str, Any]]:
        from .guide import DIAGNOSTIC_SYSTEM, diagnostics_messages, parse_diagnostics

        messages = diagnostics_messages(items, reply)
        raw = self._generate(
            sid,
            role="teaching_assess",
            system=DIAGNOSTIC_SYSTEM,
            prompt=messages[1]["content"],
            kind="teaching_plan",
        )
        return parse_diagnostics(raw, len(items))

    def _tutor(self, sid: str, session_id: str, messages: list[dict[str, str]]) -> str:
        return self._generate(
            sid,
            role="teaching_tutor",
            system=messages[0]["content"],
            prompt=messages[1]["content"],
        )

    def _generate(
        self,
        sid: str,
        *,
        role: str,
        system: str,
        prompt: str,
        kind: str | None = None,
    ) -> str:
        """Single-shot generation through the llm service, no agent session."""

        kind = kind or role
        llm = self.ctx.service("llm") if self.ctx is not None else None
        if llm is None or not hasattr(llm, "call"):
            return self._one_shot(
                sid,
                name=f"{sid} {role}",
                role=role,
                system=system,
                prompt=prompt,
                kind=kind,
            )
        response = llm.call(
            IpcMethod.GENERATE,
            role=role,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            session_id=f"teaching_{sid}_{int(time.time() * 1000)}",
        )
        if error := response.get("error"):
            raise RuntimeError(str(error.get("message") or error))
        ledger = self.ctx.service("cost") if self.ctx is not None else None
        if ledger is not None:
            try:
                ledger.record(
                    sid,
                    kind,
                    role=role,
                    model=str(response.get("model") or ""),
                    usage=response.get("usage") or {},
                )
            except Exception:  # noqa: BLE001
                LOG.warning("cost accounting failed", exc_info=True)
        return str(response.get("content") or "")

    def _emit(self, sid: str, message: str) -> None:
        if not message:
            return
        self._append(sid, "assistant", message)
        service = self._conversation_service()
        conversation_id = str(self._state(sid).get("conversation_id") or "")
        if service is not None and conversation_id:
            service.append(conversation_id, "assistant", message)


    def _sid_for_teaching_session(self, session_id: str) -> str:
        root = self.ctx.data_dir / "sessions"
        if not root.is_dir():
            return ""
        for path in root.glob("*/teaching/state.json"):
            try:
                state = json.loads(path.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if str(state.get("session_id") or "") == session_id:
                return path.parent.parent.name
        return ""

    def _reviewer_message(self, context):
        sid = self._sid_for_teaching_session(str(context.get("session_id") or ""))
        message = str((context.get("parameters") or {}).get("message") or "").strip()
        if not sid or not message:
            return {"content": [{"type": "text", "text": "没有可用的审阅会话"}], "isError": True, "details": {}}
        path = self._dir(sid) / "reviewer_messages.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "message": message}, ensure_ascii=False) + "\n")
        return {"content": [{"type": "text", "text": "已给课代表留言。"}], "details": {}}

    def _archive_plan(self, sid: str, plan_path: Path) -> None:
        if not plan_path.exists():
            return
        target = self._dir(sid) / "plan_history"
        target.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        try:
            (target / f"{stamp}.md").write_text(plan_path.read_text("utf-8"), "utf-8")
        except OSError:
            pass

    def _review(self, sid: str, materials: dict[str, Path], plan_path: Path, system: str, teacher_id: str):
        rounds = max(0, int(self.settings.get("teaching.review_rounds", 1) or 0))
        if rounds == 0:
            return
        workspace_files = dict(materials)
        workspace_files["plan.md"] = plan_path
        plan_json = self._plan_json_path(sid)
        if plan_json.exists():
            workspace_files["plan.json"] = plan_json
        readonly = list(workspace_files)
        reviewer = self.agent.create_session(
            name=f"{sid} 教案审阅",
            role="teaching_review",
            system_prompt=self._shared_system_prompt(sid, self._prompt("teaching.review_prompt", REVIEW_PROMPT)),
            tools=[AgentToolName.READ, AgentToolName.GREP, AgentToolName.GLOB],
            workspace=__import__("core.workspace", fromlist=["FileWorkspace"]).FileWorkspace(workspace_files, readonly=readonly),
        )
        try:
            messages_path = self._dir(sid) / "reviewer_messages.jsonl"
            notes = ""
            if messages_path.exists():
                notes = "\n\n教学 agent 给你的留言：\n" + messages_path.read_text("utf-8", errors="replace")
            try:
                last_plan = plan_path.read_text("utf-8")
            except OSError:
                last_plan = ""
            for index in range(rounds):
                diff = ""
                try:
                    current_plan = plan_path.read_text("utf-8")
                except OSError:
                    current_plan = ""
                if last_plan and current_plan and current_plan != last_plan:
                    diff = "\n\n教案相对上次审阅的 diff：\n```diff\n" + "".join(
                        difflib.unified_diff(
                            last_plan.splitlines(keepends=True),
                            current_plan.splitlines(keepends=True),
                            fromfile="上次",
                            tofile="本次",
                            n=2,
                        )
                    ) + "```"
                    last_plan = current_plan
                result = self.agent.run(
                    reviewer.id,
                    "请读取 plan.json 和 plan.md，按课代表视角给出建议；没有建议就输出“审阅通过”。" + notes + diff,
                )
                self._record_cost(sid, reviewer.id, result, kind="teaching_review")
                text = (result.final_message or "").strip()
                self._append(sid, "system", f"课代表审阅第 {index + 1} 轮：{text[:500]}")
                if not text or "审阅通过" in text:
                    break
                revised = self.agent.run(
                    teacher_id,
                    "课代表对教案提出了以下建议，请用 edit 只修改有问题的地方（不要整份重写），然后停止：\n\n" + text,
                )
                self._record_cost(sid, teacher_id, revised, kind="teaching_plan")
                self._archive_plan(sid, plan_path)
                self._save_state(sid, {**self._state(sid), "review_round": index + 1})
        finally:
            self.agent.close(reviewer.id)

    def _send(self, payload):
        sid = str((payload or {}).get("session_id") or "") or self._sid()
        message = _text(payload, "message", "text")
        if not sid or not message:
            return {"ok": False, "message": "请输入内容"}
        session_id = self._ensure_session(sid)
        if not session_id:
            return {"ok": False, "message": "教学会话无法恢复，请重新开始"}
        self._append(sid, "user", message)
        threading.Thread(target=self._run_turn, args=(sid, session_id, message), name=f"teaching-send-{sid}", daemon=True).start()
        return {"ok": True, "refresh": True, "message": "已发送"}

    def _run_turn(self, sid: str, session_id: str, message: str):
        try:
            phase = str(self._state(sid).get("phase") or "")
            if phase in ("teaching", "restate", "diagnostics"):
                self._guided_turn(sid, session_id, message)
            else:
                result = self._run_agent(sid, session_id, message)
                self._append(sid, "assistant", result.final_message or "（没有回答）")
        except Exception as exc:  # noqa: BLE001
            LOG.exception("teaching turn failed")
            self._append(sid, "system", f"回答失败：{exc}")
        self.ctx.ui.refresh("teaching")

    def _delete_plan(self, payload):
        sid = self._sid()
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        if sid not in self._delete_pending:
            self._delete_pending.add(sid)
            self.ctx.ui.refresh("teaching.delete_plan")
            return {"ok": True, "refresh": True, "message": "请再次点击「确认删除教案」完成删除"}
        self._delete_pending.discard(sid)
        state = self._state(sid)
        session_id = str(state.get("session_id") or "")
        if session_id:
            try:
                self.agent.close(session_id)
            except Exception:  # noqa: BLE001
                pass
        service = self._conversation_service()
        conversation_id = str(state.get("conversation_id") or "")
        if service is not None and conversation_id:
            try:
                service.delete(conversation_id)
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(self._dir(sid), ignore_errors=True)
        self.ctx.ui.refresh("teaching.delete_plan")
        return {"ok": True, "refresh": True, "message": "已删除教案、历史与相关对话"}

    def _open_plan(self, payload):
        sid = str((payload or {}).get("session_id") or "") or self._sid()
        if not sid:
            return {"ok": False, "message": "请先选择课次"}
        plan = self._dir(sid) / "plan.md"
        if not plan.exists():
            return {"ok": False, "message": "还没有教案"}
        page = self.reader.show(
            title="教案",
            docs=[{"key": "plan", "label": "教案", "path": str(plan)}],
            page_key=f"{sid}:teaching-plan",
            owner=self.id,
        )
        return {"ok": True, "open_page": page}

    # -- UI ------------------------------------------------------------
    def _progress_text(self, sid: str) -> str:
        state = self._state(sid)
        phase = str(state.get("phase") or "未开始")
        plan = self._current_plan(sid)
        if plan is None:
            return f"状态：{phase}"
        try:
            unit_index = int(state.get("unit") or 0)
            unit = plan.units[unit_index]
        except (IndexError, ValueError):
            return f"状态：{phase}"
        if phase == "restate":
            return f"第 {unit_index + 1}/{len(plan.units)} 单元「{unit.title}」· 复述检查"
        if phase == "teaching" and unit.kind == "guided":
            step = int(state.get("step") or 0) + 1
            hint = int(state.get("hint") or 0)
            total = len(unit.steps)
            suffix = f" · 提示 {hint} 级" if hint else ""
            return (
                f"第 {unit_index + 1}/{len(plan.units)} 单元「{unit.title}」"
                f"· 第 {min(step, total)}/{total} 步{suffix}"
            )
        return f"状态：{phase}"

    def _render_page(self, sid: str | None = None):
        sid = sid or self._sid()
        if not sid:
            return [{"type": BlockType.TEXT, "text": "请先选择课次。"}]
        state = self._state(sid)
        blocks: list[dict[str, Any]] = [
            {"type": BlockType.MARKDOWN, "text": f"### {self._page_title(sid)}\n\n{self._progress_text(sid)}"}
        ]
        service = self._conversation_service()
        conversation_id = str(state.get("conversation_id") or "")
        if service is not None and conversation_id and service.get(conversation_id) is not None:
            return blocks + service.render(conversation_id)
        if not state.get("session_id"):
            blocks.append({"type": BlockType.BUTTONS, "buttons": [
                {"label": "开始教学", "action": "teaching.start", "value": {"session_id": sid}, "class": "btn-solid theme-primary"}
            ]})
            return blocks
        blocks.append({"type": BlockType.BUTTONS, "buttons": [
            {"label": "查看教案", "action": "teaching.open_plan", "value": {"session_id": sid}, "class": "btn btn-sm"}
        ]})
        bubbles = []
        for entry in self._conversation(sid):
            role = {"user": "你", "assistant": "助教", "system": "系统"}.get(entry.get("role"), entry.get("role"))
            bubbles.append(
                f'<div class="conv-row conv-{entry.get("role")}"><div class="conv-role">{role}</div>'
                f'<div class="conv-bubble">{render_markdown(str(entry.get("text", "")))}</div></div>'
            )
        if bubbles:
            blocks.append({"type": BlockType.HTML, "html": '<div class="markdown prose conv-messages">' + "".join(bubbles) + "</div>"})
        blocks.append({
            "type": BlockType.FORM,
            "fields": [
                {"name": "session_id", "key": "session_id", "label": "", "type": FormInputType.STRING, "input": FormInputType.STRING, "value": sid, "hidden": True},
                {"name": "message", "key": "message", "label": "你的回答/问题", "type": FormInputType.TEXT, "input": FormInputType.TEXTAREA, "value": ""},
            ],
            "submit": {"label": "发送", "action": "teaching.send"},
        })
        hints = [
            {"label": "提示一级", "action": "teaching.hint"},
            {"label": "直接讲这一步", "action": "teaching.reveal"},
        ]
        blocks.append({"type": BlockType.BUTTONS, "buttons": [
            {"label": item["label"], "action": item["action"], "value": {"session_id": sid}, "class": "btn btn-sm"}
            for item in hints
        ]})
        return blocks

    def _render_entry(self):
        return [
            {
                "type": BlockType.BUTTONS,
                "buttons": [
                    {"label": "生成教案", "action": "teaching.start", "class": "btn-solid theme-primary"},
                    {"label": "查看教案", "action": "teaching.open_plan", "class": "btn btn-sm"},
                    {"label": "确认删除教案" if self._sid() in self._delete_pending else "删除教案", "action": "teaching.delete_plan", "class": "btn btn-sm theme-danger"},
                    {"label": "进入对话", "action": "teaching.open", "class": "btn btn-sm"},
                ],
            }
        ]

    def _render_settings(self):
        materials = str(self.settings.get("teaching.materials", "both") or "both")
        rounds = int(self.settings.get("teaching.review_rounds", 1) or 0)
        return [{
            "type": BlockType.FORM,
            "fields": [
                {"name": "materials", "key": "materials", "label": "教学材料", "type": FormInputType.SELECT, "input": FormInputType.SELECT, "value": materials,
                 "options": [{"value": "notes", "label": "笔记"}, {"value": "transcript", "label": "原始转写"}, {"value": "both", "label": "都读入"}]},
                {"name": "review_rounds", "key": "review_rounds", "label": "教案审阅轮数", "type": FormInputType.NUMBER, "input": FormInputType.NUMBER, "value": rounds},
                {"name": "ask_learning_state", "key": "ask_learning_state", "label": "允许教案 agent 主动问学情", "type": FormInputType.CHECKBOX, "input": FormInputType.CHECKBOX, "value": bool(self.settings.get("teaching.ask_learning_state", True))},
                {"name": "include_previous_notes", "key": "include_previous_notes", "label": "读取这门课之前的笔记", "type": FormInputType.CHECKBOX, "input": FormInputType.CHECKBOX, "value": bool(self.settings.get("teaching.include_previous_notes", True))},
            ],
            "submit": {"label": "保存教学设置", "action": "teaching.save_settings"},
        }]


__all__ = ["TeachingPlugin"]
