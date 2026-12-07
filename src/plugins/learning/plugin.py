"""Manage student learning assessments, hybrid search, and editable UI."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from typing import Any

import numpy as np

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.plugin import Plugin, PluginContext
from core.ui import ActionResult, BlockType, FormInputType, Side

from .embeddings import EmbeddingClient, EmbeddingError, EmbeddingSettings
from .store import (
    LEVEL_LABELS,
    Assessment,
    LearningError,
    LearningStore,
    Level,
    Record,
    VectorSpace,
)

PAGE_ID = "learning:main"
WRITE_ROLES = ("ask_instant", "ask_research", "teaching")
SEARCH_ROLES = (
    *WRITE_ROLES,
    "teaching_plan",
    "note_writer",
    "note_review",
)
RECORDS_BLOCK = "learning.records"

_ASK_TEACHING_PROMPT = (
    "## 学情检索与直接写入\n\n"
    "- 回答学生问题或开展自由对话前，先调用 `learning_search`（同时提供 `query` 与由你自行拟定的中英文核心术语/词干列表 `keywords`）检索相关知识点与前置方法的学情，按掌握程度调整讲解深度．\n"
    "- 当学生在提问、陈述或作答中明确展现出对某知识点或方法的掌握程度（`unfamiliar` / `impression` / `understand` / `proficient`）时，调用 `record_learning` 直接写入或更新学情记录（无需等待学生手动确认）．不得仅因学生发问、跳过或沉默就记为 `unfamiliar`．"
)

_PLAN_PROMPT = (
    "## 学情检索与教案适配\n\n"
    "- 编写教案前，调用 `learning_search`（提供 `query` 与中英文核心术语 `keywords`）检索本课涉及的前置概念与方法学情：对已达 `proficient` 的前置或常规方法标记为从简（`brief: true`），对 `unfamiliar` 或 `impression` 的薄弱环节补充引导铺垫．"
)

_NOTE_WRITER_PROMPT = (
    "## 学情联动写作\n\n"
    "- 确定完整笔记大纲前，先用 `learning_search`（传入 `query` 及自行拟定的中英文核心术语/符号词干列表 `keywords`）检索本课涉及的前置概念、常用推导方法与定理学情．\n"
    "- 对学生已达 `proficient` 的常规方法或前置推导，自动略去重复的机械演算步骤、仅作简要结论性概括；对 `unfamiliar` 或 `impression` 的薄弱前置或易错环节，在需要处用 `{+…+}` 或 `::: fill` 补齐详细过渡推导．\n"
    "- 本课新授核心定理的完整命题、必要前提与反例仍须保留．未检索到记录视为未评估，按当前内容范围正常展开．"
)

_NOTE_REVIEW_PROMPT = (
    "## 学情联动审阅豁免\n\n"
    "- 审查步骤省略或详略问题前，必须用 `learning_search`（传入与知识点对应的中英文核心术语 `keywords`）核对学生学情．\n"
    "- 若文稿从简略写或跳过的常规方法、前置推导经 `learning_search` 核实确属 `proficient`，属于预期的个性化精简，必须予以豁免，不得判为遗漏缺陷（P0–P2）；但若删去了本课新授核心命题本身的成立前提或导致逻辑断裂，仍按实际影响定级．"
)


def _values(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    nested = payload.get("values")
    return nested if isinstance(nested, Mapping) else payload


def _assessment(values: Mapping[str, Any]) -> Assessment:
    topic = values.get("topic")
    if not isinstance(topic, str) or not topic.strip():
        raise LearningError("请填写知识点或方法．")
    evidence = values.get("evidence")
    if not isinstance(evidence, str) or not evidence.strip():
        raise LearningError("请填写判断依据．")
    try:
        level = Level(values.get("level"))
    except ValueError:
        raise LearningError("请选择有效的掌握程度．") from None
    return Assessment(topic.strip(), level, evidence.strip())


def _record_id(value: Any) -> int:
    if type(value) is not int or not 1 <= value < 1 << 63:
        raise LearningError("记录 ID 无效．请刷新列表后重试．")
    return value


def _form_id(values: Mapping[str, Any]) -> int:
    raw = values.get("id")
    if isinstance(raw, str):
        try:
            raw = int(raw)
        except ValueError:
            pass
    return _record_id(raw)


def _text(text: str, **fields: Any) -> dict[str, Any]:
    return {"type": BlockType.TEXT, "text": text, **fields}


def _assessment_text(assessment: Assessment) -> str:
    return (
        f"知识点或方法：{assessment.topic}\n"
        f"掌握程度：{LEVEL_LABELS[assessment.level]}\n"
        f"判断依据：{assessment.evidence}"
    )


def _tool_error(error: LearningError | EmbeddingError) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": str(error)}],
        "details": {},
        "isError": True,
    }


def _normalize_needles(query: str, keywords: Sequence[str]) -> list[str]:
    """Deduplicate non-empty needles for pure substring matching (no tokenizer)."""
    seen: set[str] = set()
    needles: list[str] = []
    for raw in (*keywords, query):
        if not isinstance(raw, str):
            continue
        cleaned = raw.strip().lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            needles.append(cleaned)
    return needles


def _substring_scores(
    records: Sequence[Record], query: str, keywords: Sequence[str]
) -> np.ndarray:
    """Compute tokenizer-free case-insensitive substring match scores."""
    scores = np.zeros(len(records), dtype=np.float64)
    needles = _normalize_needles(query, keywords)
    if not needles or not records:
        return scores
    for idx, record in enumerate(records):
        topic_low = record.assessment.topic.strip().lower()
        evidence_low = record.assessment.evidence.strip().lower()
        total = 0.0
        for needle in needles:
            if needle == topic_low:
                total += 3.0
            elif needle in topic_low:
                coverage = min(1.0, len(needle) / max(len(topic_low), 1))
                total += 2.0 + 0.5 * coverage
            elif len(topic_low) >= 2 and topic_low in needle:
                total += 1.6
            if needle in evidence_low:
                total += 0.8
        scores[idx] = total
    return scores


class LearningService:
    """Public service facade for reading, searching, and directly recording mastery."""

    __slots__ = ("_plugin",)

    def __init__(self, plugin: LearningPlugin) -> None:
        self._plugin = plugin

    def records(self) -> list[Record]:
        return self._plugin.store.records()

    def record(
        self,
        topic: str,
        level: str | Level,
        evidence: str,
        *,
        record_id: int | None = None,
    ) -> dict[str, Any]:
        assessment = _assessment(
            {
                "topic": topic,
                "level": level.value if isinstance(level, Level) else level,
                "evidence": evidence,
            }
        )
        saved_id, created = self._plugin.store.upsert(assessment, record_id=record_id)
        self._plugin.ctx.ui.refresh(self._plugin.id)
        return {
            "id": saved_id,
            "created": created,
            "topic": assessment.topic,
            "level": assessment.level.value,
            "evidence": assessment.evidence,
        }

    def search(
        self,
        query: str,
        *,
        keywords: Sequence[str] = (),
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        return self._plugin.search_records(query, keywords=keywords, limit=limit)

    def sync_extensions(self) -> None:
        self._plugin.sync_extensions()


class LearningPlugin(Plugin):
    id = "learning"
    requires = ("settings", "agent")
    optional_requires = ("ask", "notes")
    provides = ("learning",)
    action_namespace = "learning"

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.store = LearningStore(ctx.data_dir / self.id / "assessments.sqlite3")
        self._embedding_settings = EmbeddingSettings(ctx)
        self._encoder = EmbeddingClient()
        self._service = LearningService(self)
        ctx.register_service(self.id, self._service)

        for action, handler in (
            ("learning.save", self._save_record),
            (
                "learning.remove",
                partial(self._apply_id, self.store.remove, "已删除学情记录．"),
            ),
            ("learning.search", self._search_action),
            ("learning.rebuild_index", self._rebuild_index),
            (
                "learning.open_page",
                lambda _payload: ActionResult(open_page=PAGE_ID, refresh=False),
            ),
        ):
            ctx.ui.register_action(action, handler, plugin_id=self.id)

        ctx.ui.add_page(
            PAGE_ID,
            "学情档案",
            render=self._render_page,
            icon="mortarboard",
            order=18,
            plugin_id=self.id,
        )
        ctx.ui.register_command(
            "learning.open",
            "学情档案",
            icon="mortarboard",
            description="查看、搜索、新增与编辑学生学情记录",
            category="视图",
            order=18,
            page_id=PAGE_ID,
            keywords="learning mastery assessment 学情 掌握程度 编辑",
            plugin_id=self.id,
        )
        ctx.ui.add_tab(Side.RIGHT, self.id, "学情", order=17, plugin_id=self.id)
        ctx.ui.add_toolbox_item(
            self.id,
            "learning.panel",
            "",
            render=self._render_sidebar,
            plugin_id=self.id,
        )
        self.settings.register_section(self.id, "学情", self._render_settings)
        self.sync_extensions()

    def teardown(self) -> None:
        self.settings.unregister_section(self.id)
        self._encoder.close()
        self.store.close()

    def sync_extensions(self) -> None:
        agent = self.ctx.require("agent")
        agent.unregister_extensions(self.id)
        registered = {role["id"] for role in agent.list_roles()}

        search_roles = tuple(role for role in SEARCH_ROLES if role in registered)
        if search_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="learning-search",
                    roles=search_roles,
                    tools=(
                        AgentExtensionTool(
                            name="learning_search",
                            label="查询学情",
                            description=(
                                "按混合检索（可选向量相似度 + 由你拟定的关键词直接子串模糊匹配，不作分词）查询学情记录．"
                                "调用时请同时填写自然语言 `query` 与覆盖中英文核心术语、词干或别名的 `keywords` 数组．"
                                "返回记录 ID、知识点或方法、掌握程度、依据和分数．"
                                "未找到记录仅表示尚未评估，不表示学生不了解．"
                            ),
                            parameters={
                                "type": "object",
                                "properties": {
                                    "query": {
                                        "type": "string",
                                        "minLength": 1,
                                        "description": "用于检索学情的语义查询或主题名称．",
                                    },
                                    "keywords": {
                                        "type": "array",
                                        "items": {"type": "string", "minLength": 1},
                                        "description": "由调用方自行编写的中英文核心关键词、词干或同义写法列表，直接按子串模糊匹配．",
                                    },
                                    "limit": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "default": 5,
                                    },
                                },
                                "required": ["query"],
                                "additionalProperties": False,
                            },
                            handler=self._search_tool,
                        ),
                    ),
                ),
            )

        write_roles = tuple(role for role in WRITE_ROLES if role in registered)
        if write_roles:
            agent.register_extension(
                self.id,
                AgentExtension(
                    id="learning-record",
                    roles=write_roles,
                    prompt=_ASK_TEACHING_PROMPT,
                    tools=(
                        AgentExtensionTool(
                            name="record_learning",
                            label="记录学情",
                            description=(
                                "直接写入或更新一条学情记录（即时生效，学生在学情档案页可随时编辑或删除）．"
                                "更新已有记录时可传入 `learning_search` 返回的 `id`；若同名知识点已存在也会自动合并更新．"
                                "知识点或方法请使用规范通用名称（推荐中英对照或标准术语，例如 `integration by parts (分部积分)`）．"
                                "必须用完整句子转写学生的陈述或解题表现作为 `evidence`，保留原意，不得直接逐字引用学生原话．"
                                "不得把单纯提问、沉默或请求换一种解法当作 `unfamiliar` 的依据．\n"
                                "- unfamiliar：学生明确表示不了解该知识点，或缺少该前置概念．\n"
                                "- impression：学生能说出大致用途，但条件或细节不清楚．\n"
                                "- understand：学生看得懂给出的推导，在提示下能跟上步骤．\n"
                                "- proficient：学生能独立表述条件并独立运用该方法完成推导．"
                            ),
                            parameters={
                                "type": "object",
                                "properties": {
                                    "id": {"type": "integer", "minimum": 1},
                                    "topic": {"type": "string", "minLength": 1},
                                    "level": {
                                        "type": "string",
                                        "enum": [level.value for level in Level],
                                    },
                                    "evidence": {"type": "string", "minLength": 1},
                                    "source_message": {
                                        "type": "integer",
                                        "minimum": 1,
                                        "description": "从最近一条学生消息倒数，1 为最近一条．",
                                    },
                                },
                                "required": ["topic", "level", "evidence"],
                                "additionalProperties": False,
                            },
                            handler=self._record_tool,
                            needs_student_source=True,
                        ),
                    ),
                ),
            )

        for ext_id, role_name, prompt_text in (
            ("learning-plan-guide", "teaching_plan", _PLAN_PROMPT),
            ("learning-note-writer", "note_writer", _NOTE_WRITER_PROMPT),
            ("learning-note-review", "note_review", _NOTE_REVIEW_PROMPT),
        ):
            if role_name in registered:
                agent.register_extension(
                    self.id,
                    AgentExtension(
                        id=ext_id,
                        roles=(role_name,),
                        prompt=prompt_text,
                    ),
                )

    def _record_tool(self, context: dict[str, Any]) -> dict[str, Any]:
        values = context["parameters"]
        try:
            assessment = _assessment(values)
            student_source = context.get("student_source")
            messages = student_source() if student_source is not None else ()
            source_message = values.get("source_message", 1)
            if type(source_message) is not int or not 1 <= source_message <= len(
                messages
            ):
                raise LearningError("请选择一条存在的学生消息作为依据．")
            if assessment.evidence.strip() in messages[-source_message]:
                raise LearningError("请转写判断依据，不要直接引用学生消息．")
            record_id = _record_id(values["id"]) if "id" in values else None
            saved_id, created = self.store.upsert(assessment, record_id=record_id)
        except LearningError as error:
            return _tool_error(error)
        self.ctx.ui.refresh(self.id)
        return {
            "content": [
                {
                    "type": "text",
                    "text": "已直接写入学情记录．"
                    if created
                    else "已直接更新学情记录．",
                }
            ],
            "details": {
                "record_id": saved_id,
                "created": created,
                "status": "saved",
            },
        }

    def search_records(
        self,
        query: str,
        *,
        keywords: Sequence[str] = (),
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        generation = self.store.begin_search()
        if generation is None:
            return []
        config = self._embedding_settings.optional_snapshot()
        if config is None:
            records = self.store.all_records(generation)
            kw_scores = _substring_scores(records, query, keywords)
            matched_indices = [
                idx for idx, score in enumerate(kw_scores) if score > 0.0
            ]
            if not matched_indices:
                return []
            order = sorted(matched_indices, key=lambda idx: (-kw_scores[idx], idx))[
                :limit
            ]
            return [
                {
                    "id": records[idx].id,
                    "topic": records[idx].assessment.topic,
                    "level": records[idx].assessment.level.value,
                    "evidence": records[idx].assessment.evidence,
                    "score": float(kw_scores[idx]),
                }
                for idx in order
            ]

        try:
            query_batch = self._encoder.embed(config, [query])
            query_vector = query_batch.vectors[0]
            space = VectorSpace(
                config.base_url, config.model, query_batch.model, len(query_vector)
            )
            indexed = self.store.indexed_records(space, generation)
            missing = [record for record, blob in indexed if blob is None]
            if missing:
                batch = self._encoder.embed(
                    config, [record.assessment.topic for record in missing]
                )
                if (
                    batch.model != space.response_model
                    or batch.vectors.shape[1] != space.dimensions
                ):
                    raise EmbeddingError(
                        "搜索失败：向量端点返回的模型或维数不一致．请检查向量模型设置．"
                    )
                self.store.save_vectors(
                    space,
                    generation,
                    (
                        (
                            record.id,
                            record.assessment.topic,
                            vector.astype("<f4", copy=False).tobytes(),
                        )
                        for record, vector in zip(missing, batch.vectors, strict=True)
                    ),
                )
                indexed = self.store.indexed_records(space, generation)
        except EmbeddingError as err:
            if "模型或维数不一致" in str(err) or not keywords:
                raise
            records = self.store.all_records(generation)
            kw_scores = _substring_scores(records, query, keywords)
            matched_indices = [
                idx for idx, score in enumerate(kw_scores) if score > 0.0
            ]
            order = sorted(matched_indices, key=lambda idx: (-kw_scores[idx], idx))[
                :limit
            ]
            return [
                {
                    "id": records[idx].id,
                    "topic": records[idx].assessment.topic,
                    "level": records[idx].assessment.level.value,
                    "evidence": records[idx].assessment.evidence,
                    "score": float(kw_scores[idx]),
                }
                for idx in order
            ]

        matched = [(record, blob) for record, blob in indexed if blob is not None]
        if not matched:
            return []
        matrix = np.empty((len(matched), space.dimensions), dtype=np.float32)
        for index, (_, blob) in enumerate(matched):
            matrix[index] = np.frombuffer(blob, dtype="<f4")
        dense_scores = (matrix @ query_vector).astype(np.float64)
        records_only = [record for record, _ in matched]
        kw_scores = _substring_scores(records_only, query, keywords)

        if np.any(kw_scores > 0.0):
            dense_order = np.argsort(-dense_scores, kind="stable")
            dense_rank = np.empty(len(matched), dtype=np.float64)
            dense_rank[dense_order] = np.arange(len(matched), dtype=np.float64)

            kw_order = np.argsort(-kw_scores, kind="stable")
            kw_rank = np.empty(len(matched), dtype=np.float64)
            kw_rank[kw_order] = np.arange(len(matched), dtype=np.float64)

            rrf = 1.0 / (60.0 + dense_rank) + np.where(
                kw_scores > 0.0, 1.2 / (60.0 + kw_rank), 0.0
            )
            scores = (
                0.5 * dense_scores + 0.5 * np.minimum(1.0, kw_scores / 2.5) + 10.0 * rrf
            )
        else:
            scores = dense_scores

        # The store orders records by ID. A stable sort preserves this order for ties.
        order = np.argsort(-scores, kind="stable")[:limit]
        return [
            {
                "id": matched[index][0].id,
                "topic": matched[index][0].assessment.topic,
                "level": matched[index][0].assessment.level.value,
                "evidence": matched[index][0].assessment.evidence,
                "score": float(scores[index]),
            }
            for index in order
        ]

    def _search_tool(self, context: dict[str, Any]) -> dict[str, Any]:
        values = context["parameters"]
        query = values.get("query")
        raw_keywords = values.get("keywords")
        limit = values.get("limit", 5)
        if not isinstance(query, str) or not query.strip():
            return _tool_error(LearningError("请填写搜索文本．"))
        if raw_keywords is None:
            keywords: list[str] = []
        elif isinstance(raw_keywords, list) and all(
            isinstance(item, str) for item in raw_keywords
        ):
            keywords = [item.strip() for item in raw_keywords if item.strip()]
        else:
            return _tool_error(LearningError("关键词列表必须是字符串组成的数组．"))
        if type(limit) is not int or limit < 1:
            return _tool_error(LearningError("搜索结果数量必须是正整数．"))
        try:
            rows = self.search_records(query, keywords=keywords, limit=limit)
        except (LearningError, EmbeddingError) as error:
            return _tool_error(error)
        return {
            "content": [{"type": "text", "text": json.dumps(rows, ensure_ascii=False)}],
            "details": {},
        }

    def _search_action(self, payload: dict[str, Any]) -> ActionResult:
        form = _values(payload)
        query = form.get("query", "")
        raw_keywords = form.get("keywords", "")
        if not isinstance(query, str):
            return ActionResult(ok=False, message="请填写搜索文本．", refresh=False)
        extra_keywords: list[str] = []
        if isinstance(raw_keywords, str) and raw_keywords.strip():
            extra_keywords = [
                part.strip()
                for part in raw_keywords.replace("，", ",").split(",")
                if part.strip()
            ]
        if not query.strip() and not extra_keywords:
            return ActionResult(data={"blocks": None}, refresh=False)
        effective_query = query.strip() or extra_keywords[0]
        try:
            rows = self.search_records(effective_query, keywords=extra_keywords)
        except (LearningError, EmbeddingError) as error:
            return ActionResult(ok=False, message=str(error), refresh=False)
        blocks = [
            _text(
                f"记录 #{row['id']}\n"
                f"{_assessment_text(Assessment(row['topic'], Level(row['level']), row['evidence']))}\n"
                f"匹配分数：{row['score']:.3f}",
                id=f"learning.match.{row['id']}",
            )
            for row in rows
        ]
        return ActionResult(
            data={"blocks": blocks or [_text("未找到匹配的学情记录．")]},
            refresh=False,
        )

    def _rebuild_index(self, _payload: dict[str, Any]) -> ActionResult:
        self.store.clear_vectors()
        return ActionResult(message="已清除旧索引．下次搜索时重建．", refresh=False)

    def _save_record(self, payload: dict[str, Any]) -> ActionResult:
        values = _values(payload)
        try:
            assessment = _assessment(values)
            if "id" in values and str(values["id"]).strip():
                self.store.update(_form_id(values), assessment)
            else:
                self.store.upsert(assessment)
        except LearningError as error:
            return ActionResult(ok=False, message=str(error), refresh=False)
        return ActionResult(message="已保存学情记录．")

    @staticmethod
    def _apply_id(
        apply: Callable[[int], None], message: str, payload: dict[str, Any]
    ) -> ActionResult:
        try:
            apply(_form_id(_values(payload)))
        except LearningError as error:
            return ActionResult(ok=False, message=str(error), refresh=False)
        return ActionResult(message=message)

    @staticmethod
    def _record_form(
        assessment: Assessment | None = None,
        record_id: int | None = None,
        *,
        prefix: str = "learning",
    ) -> dict[str, Any]:
        level_options = [{"value": "", "label": "选择掌握程度"}]
        level_options.extend(
            {"value": level.value, "label": label}
            for level, label in LEVEL_LABELS.items()
        )
        fields: list[dict[str, Any]] = [
            {
                "name": "topic",
                "label": "知识点或方法",
                "input": FormInputType.TEXTAREA,
                "value": assessment.topic if assessment else "",
                "rows": 2,
            },
            {
                "name": "level",
                "label": "掌握程度",
                "input": FormInputType.SELECT,
                "value": assessment.level.value if assessment else "",
                "options": level_options,
            },
            {
                "name": "evidence",
                "label": "判断依据",
                "placeholder": "用完整句子概述依据",
                "input": FormInputType.TEXTAREA,
                "value": assessment.evidence if assessment else "",
                "rows": 2,
            },
        ]
        if record_id is not None:
            fields.append({"name": "id", "value": record_id, "hidden": True})
        return {
            "type": BlockType.FORM,
            "id": f"{prefix}.record.{record_id}"
            if record_id is not None
            else f"{prefix}.create",
            "title": "编辑记录" if record_id is not None else "新建记录",
            "fields": fields,
            "submit": {
                "label": "保存记录",
                "action": "learning.save",
                "class": "btn-solid theme-primary btn-sm"
                if record_id is not None
                else "btn-solid theme-primary",
            },
        }

    def _editor_blocks(self, *, prefix: str = "learning") -> list[dict[str, Any]]:
        records = self.store.records()
        blocks_id = RECORDS_BLOCK if prefix == "learning" else f"{prefix}.records"
        record_list = (
            {
                "type": BlockType.CARDS,
                "id": blocks_id,
                "items": [
                    {
                        "id": record.id,
                        "title": f"记录 #{record.id} · {LEVEL_LABELS[record.assessment.level]}",
                        "blocks": [
                            self._record_form(
                                record.assessment, record.id, prefix=prefix
                            )
                        ],
                        "actions": [
                            {
                                "label": "删除记录",
                                "action": "learning.remove",
                                "value": {"id": record.id},
                                "class": "btn-solid theme-danger btn-sm",
                            }
                        ],
                    }
                    for record in records
                ],
            }
            if records
            else _text(
                "还没有学情记录．可在上方手动新建，或在问答与交互式教学中自动积累．",
                id=blocks_id,
            )
        )
        return [
            self._record_form(prefix=prefix),
            {
                "type": BlockType.FORM,
                "id": f"{prefix}.search",
                "title": "搜索学情",
                "fields": [
                    {
                        "name": "query",
                        "label": "搜索文本",
                        "placeholder": "输入中英文术语或子串直接模糊检索",
                        "input": FormInputType.TEXT,
                    },
                    {
                        "name": "keywords",
                        "label": "补充关键词（逗号分隔，可选）",
                        "placeholder": "例如：Cauchy, 柯西积分",
                        "input": FormInputType.TEXT,
                    },
                ],
                "submit": {
                    "label": "搜索",
                    "action": "learning.search",
                    "class": "btn-outline theme-secondary",
                },
                "result": {"fallback_id": blocks_id},
            },
            record_list,
        ]

    def _render_page(self) -> list[dict[str, Any]]:
        records = self.store.records()
        counts = {level: 0 for level in Level}
        for rec in records:
            counts[rec.assessment.level] += 1
        summary = [
            ["总记录数", str(len(records))],
            *[
                [LEVEL_LABELS[level], str(counts[level])]
                for level in (
                    Level.PROFICIENT,
                    Level.UNDERSTAND,
                    Level.IMPRESSION,
                    Level.UNFAMILIAR,
                )
            ],
        ]
        return [
            {"type": BlockType.KEYVALUE, "items": summary},
            *self._editor_blocks(prefix="learning"),
        ]

    def _render_sidebar(self) -> list[dict[str, Any]]:
        records = self.store.records()
        blocks: list[dict[str, Any]] = [
            {
                "type": BlockType.BUTTONS,
                "id": "learning.open_btn",
                "buttons": [
                    {
                        "label": f"管理学情档案（{len(records)}）",
                        "action": "learning.open_page",
                        "class": "btn-solid theme-primary",
                    }
                ],
            }
        ]
        if not records:
            blocks.append(
                _text(
                    "暂无学情记录．问答与教学过程中会自动记录，也可点击上方按钮手动编辑．"
                )
            )
            return blocks
        for record in reversed(records[-8:]):
            blocks.append(
                _text(
                    f"#{record.id} {record.assessment.topic}（{LEVEL_LABELS[record.assessment.level]}）\n"
                    f"{record.assessment.evidence}",
                    id=f"learning.sidebar.{record.id}",
                )
            )
        return blocks

    def _render_settings(self) -> list[dict[str, Any]]:
        return [
            self._embedding_settings.render(),
            {
                "type": BlockType.BUTTONS,
                "id": "learning.index",
                "buttons": [
                    {"label": "重建索引", "action": "learning.rebuild_index"},
                    {
                        "label": "打开学情档案页",
                        "action": "learning.open_page",
                        "class": "btn-outline theme-primary",
                    },
                ],
            },
            *self._editor_blocks(prefix="learning"),
        ]
