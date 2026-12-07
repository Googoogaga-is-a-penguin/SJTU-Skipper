"""Data models, parser, renderer, and state machine for Socratic discovery teaching."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

PLAN_JSON_NAME = "plan.json"
PLAN_DRAFT_JSON_NAME = "plan.draft.json"
PLAN_MD_NAME = "plan.md"
PLAN_DRAFT_MD_NAME = "plan.draft.md"
QUESTION_MARKER = "<!-- teaching-question -->\n"

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.DOTALL)


class Stage(StrEnum):
    MOTIVATION = "motivation"
    FORMULATION = "formulation"
    PROOF = "proof"


STAGE_LABELS = {
    Stage.MOTIVATION: "动机探索",
    Stage.FORMULATION: "命题猜想与表述",
    Stage.PROOF: "自主推导与证明",
}


class Verdict(StrEnum):
    ACHIEVED = "achieved"
    PARTIAL = "partial"
    MISCONCEPTION = "misconception"
    STUCK = "stuck"
    QUESTION = "question"


@dataclass(frozen=True, slots=True)
class MotivationStage:
    scenario: str
    opening_question: str
    target_insight: str
    hints: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FormulationStage:
    opening_question: str
    target_statement: str
    boundary_probes: tuple[str, ...]
    hints: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ProofMilestone:
    goal: str
    opening_question: str
    hints: tuple[str, ...]
    reference_step: str


@dataclass(frozen=True, slots=True)
class ProofStage:
    milestones: tuple[ProofMilestone, ...]
    reference_proof: str


@dataclass(frozen=True, slots=True)
class DiscoveryUnit:
    id: str
    topic: str
    kind: str
    prerequisites: tuple[str, ...]
    brief: bool
    motivation: MotivationStage
    formulation: FormulationStage
    proof: ProofStage


@dataclass(frozen=True, slots=True)
class DiscoveryPlan:
    title: str
    overview: str
    units: tuple[DiscoveryUnit, ...]


@dataclass(frozen=True, slots=True)
class DiscoveryProgress:
    unit: int = 0
    stage: Stage = Stage.MOTIVATION
    milestone: int = 0
    hint: int = 0
    hints_used: int = 0
    revealed: bool = False
    paused: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["stage"] = str(self.stage)
        return data

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> DiscoveryProgress:
        return DiscoveryProgress(
            unit=max(0, int(raw.get("unit", 0))),
            stage=Stage(raw.get("stage", Stage.MOTIVATION)),
            milestone=max(0, int(raw.get("milestone", 0))),
            hint=max(0, int(raw.get("hint", 0))),
            hints_used=max(0, int(raw.get("hints_used", 0))),
            revealed=bool(raw.get("revealed", False)),
            paused=bool(raw.get("paused", False)),
        )


@dataclass(frozen=True, slots=True)
class AssessmentResult:
    verdict: Verdict
    gap_or_flaw: str = ""


@dataclass(frozen=True, slots=True)
class ActiveStageView:
    """Spoiler-isolated view of the active stage."""

    unit: DiscoveryUnit
    unit_index: int
    total_units: int
    stage: Stage
    milestone_index: int
    total_milestones: int
    prompt_question: str
    goal: str
    reference: str
    hints: tuple[str, ...]
    public_context: str
    boundary_probes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class TeachingTurn:
    progress: DiscoveryProgress | None
    question: str = ""
    prerequisite: bool = False
    prerequisite_topic: str = ""
    index: int = -1

    @staticmethod
    def from_messages(messages: list[dict[str, Any]]) -> TeachingTurn:
        question = ""
        prerequisite = False
        prerequisite_topic = ""
        latest = -1
        for index in range(len(messages) - 1, -1, -1):
            row = messages[index]
            if row["role"] != "assistant":
                continue
            data = row.get("data", {})
            if latest < 0:
                latest = index
                question = str(data.get("question", "") or "")
                prerequisite = bool(data.get("prerequisite", False))
                prerequisite_topic = str(data.get("prerequisite_topic", "") or "")
            if "discovery" in data and isinstance(data["discovery"], dict):
                try:
                    prog = DiscoveryProgress.from_dict(data["discovery"])
                except (ValueError, TypeError, KeyError):
                    prog = None
                return TeachingTurn(
                    prog, question, prerequisite, prerequisite_topic, latest
                )
        return TeachingTurn(None, question, prerequisite, prerequisite_topic, latest)


def _req_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"教案字段 {field_name} 必须是非空字符串．")
    return value.strip()


def _str_tuple(
    value: object,
    field_name: str,
    *,
    allow_empty: bool = False,
    fallback: tuple[str, ...] = (),
) -> tuple[str, ...]:
    if value is None:
        if fallback:
            return fallback
        if allow_empty:
            return ()
        raise ValueError(f"教案字段 {field_name} 必须是数组．")
    if isinstance(value, str) and value.strip():
        return (value.strip(),)
    if not isinstance(value, list):
        raise ValueError(f"教案字段 {field_name} 必须是数组．")
    items = tuple(
        item.strip() for item in value if isinstance(item, str) and item.strip()
    )
    if len(items) != len(value) and any(not isinstance(x, str) for x in value):
        raise ValueError(f"教案字段 {field_name} 元素必须是非空字符串．")
    if not items and fallback:
        return fallback
    if not allow_empty and not items:
        raise ValueError(f"教案字段 {field_name} 不能为空数组．")
    return items


def parse_discovery_plan(text: str) -> DiscoveryPlan:
    """Validate and parse structured ``plan.json``."""
    cleaned = text.strip()
    if m := _JSON_BLOCK_RE.search(cleaned):
        cleaned = m.group(1).strip()
    try:
        raw = json.loads(cleaned)
    except ValueError as exc:
        raise ValueError("教案 JSON 语法无效．请重新生成教案．") from exc
    if not isinstance(raw, dict):
        raise ValueError("教案根对象必须是 JSON 对象．")

    title = _req_str(raw.get("title"), "title")
    overview = _req_str(raw.get("overview"), "overview")
    raw_units = raw.get("units")
    if not isinstance(raw_units, list) or not raw_units:
        raise ValueError("教案必须至少包含一个教学单元（units）．")

    units: list[DiscoveryUnit] = []
    for idx, item in enumerate(raw_units, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {idx} 个单元必须是对象．")
        unit_id = str(item.get("id") or f"unit_{idx}").strip()
        topic = _req_str(item.get("topic"), f"units[{idx}].topic")
        kind = str(item.get("kind") or "theorem").strip()
        prereqs = _str_tuple(
            item.get("prerequisites", []),
            f"units[{idx}].prerequisites",
            allow_empty=True,
        )
        brief = bool(item.get("brief", False))

        mot_raw = item.get("motivation")
        if not isinstance(mot_raw, dict):
            raise ValueError(f"units[{idx}].motivation 必须是对象．")
        motivation = MotivationStage(
            scenario=_req_str(
                mot_raw.get("scenario"), f"units[{idx}].motivation.scenario"
            ),
            opening_question=_req_str(
                mot_raw.get("opening_question"),
                f"units[{idx}].motivation.opening_question",
            ),
            target_insight=_req_str(
                mot_raw.get("target_insight"),
                f"units[{idx}].motivation.target_insight",
            ),
            hints=_str_tuple(
                mot_raw.get("hints"),
                f"units[{idx}].motivation.hints",
                fallback=(
                    "观察上述情景中朴素结论失效的具体位置，思考需要补充怎样的控制条件．",
                ),
            ),
        )

        form_raw = item.get("formulation")
        if not isinstance(form_raw, dict):
            raise ValueError(f"units[{idx}].formulation 必须是对象．")
        probes = _str_tuple(
            form_raw.get("boundary_probes", []),
            f"units[{idx}].formulation.boundary_probes",
            allow_empty=True,
        )
        formulation = FormulationStage(
            opening_question=_req_str(
                form_raw.get("opening_question"),
                f"units[{idx}].formulation.opening_question",
            ),
            target_statement=_req_str(
                form_raw.get("target_statement"),
                f"units[{idx}].formulation.target_statement",
            ),
            boundary_probes=probes,
            hints=_str_tuple(
                form_raw.get("hints"),
                f"units[{idx}].formulation.hints",
                fallback=probes
                or ("对照前一步动机，检查命题的量词次序与全部必要前提是否齐备．",),
            ),
        )

        proof_raw = item.get("proof")
        if not isinstance(proof_raw, dict):
            raise ValueError(f"units[{idx}].proof 必须是对象．")
        raw_ms = proof_raw.get("milestones")
        if not isinstance(raw_ms, list) or not raw_ms:
            raise ValueError(f"units[{idx}].proof.milestones 必须是非空数组．")
        milestones = tuple(
            ProofMilestone(
                goal=_req_str(m.get("goal"), f"units[{idx}].proof.milestones.goal"),
                opening_question=_req_str(
                    m.get("opening_question"),
                    f"units[{idx}].proof.milestones.opening_question",
                ),
                hints=_str_tuple(
                    m.get("hints"),
                    f"units[{idx}].proof.milestones.hints",
                    fallback=(
                        "结合本步推理目标与已确立的定理前提，写出关键不等式或构造．",
                    ),
                ),
                reference_step=_req_str(
                    m.get("reference_step"),
                    f"units[{idx}].proof.milestones.reference_step",
                ),
            )
            for m in raw_ms
            if isinstance(m, dict)
        )
        if len(milestones) != len(raw_ms):
            raise ValueError(f"units[{idx}].proof.milestones 元素必须是对象．")
        proof = ProofStage(
            milestones=milestones,
            reference_proof=_req_str(
                proof_raw.get("reference_proof"),
                f"units[{idx}].proof.reference_proof",
            ),
        )
        units.append(
            DiscoveryUnit(
                id=unit_id,
                topic=topic,
                kind=kind,
                prerequisites=prereqs,
                brief=brief,
                motivation=motivation,
                formulation=formulation,
                proof=proof,
            )
        )

    return DiscoveryPlan(title=title, overview=overview, units=tuple(units))


def render_plan_markdown(plan: DiscoveryPlan) -> str:
    """Render human-readable Markdown lesson plan from structured ``DiscoveryPlan``."""
    lines: list[str] = [
        f"# {plan.title}",
        "",
        plan.overview,
        "",
    ]
    for idx, unit in enumerate(plan.units, 1):
        badge = "（学情已熟练 · 从简）" if unit.brief else ""
        lines.append(f"## 单元 {idx}：{unit.topic} [{unit.kind}]{badge}")
        lines.append("")
        if unit.prerequisites:
            lines.append("- **前置知识**：" + "、".join(unit.prerequisites))
            lines.append("")
        lines.extend(
            [
                "### 1. 动机探索（情景引出）",
                "",
                f"- **探索情景**：{unit.motivation.scenario}",
                f"- **引导提问**：{unit.motivation.opening_question}",
                f"- **核心洞察**：{unit.motivation.target_insight}",
                "",
                "### 2. 命题猜想与表述",
                "",
                f"- **引导提问**：{unit.formulation.opening_question}",
                f"- **目标命题**：{unit.formulation.target_statement}",
            ]
        )
        if unit.formulation.boundary_probes:
            lines.append(
                "- **边界反例追问**：" + "；".join(unit.formulation.boundary_probes)
            )
        lines.extend(["", "### 3. 自主推导与证明", ""])
        for m_idx, ms in enumerate(unit.proof.milestones, 1):
            lines.append(f"{m_idx}. **{ms.goal}** — 提问：{ms.opening_question}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def resolve_stage_view(
    plan: DiscoveryPlan, progress: DiscoveryProgress | None
) -> ActiveStageView | None:
    if progress is None or progress.paused or progress.unit >= len(plan.units):
        return None
    unit = plan.units[progress.unit]
    total_units = len(plan.units)
    total_ms = len(unit.proof.milestones)

    if progress.stage == Stage.MOTIVATION:
        return ActiveStageView(
            unit=unit,
            unit_index=progress.unit,
            total_units=total_units,
            stage=Stage.MOTIVATION,
            milestone_index=0,
            total_milestones=total_ms,
            prompt_question=unit.motivation.opening_question,
            goal="从具体情景或反例中发现朴素方法的局限，说出需要引入怎样的新概念或新工具．",
            reference=unit.motivation.target_insight,
            hints=unit.motivation.hints,
            public_context=f"当前探索情景：\n{unit.motivation.scenario}",
        )

    if progress.stage == Stage.FORMULATION:
        return ActiveStageView(
            unit=unit,
            unit_index=progress.unit,
            total_units=total_units,
            stage=Stage.FORMULATION,
            milestone_index=0,
            total_milestones=total_ms,
            prompt_question=unit.formulation.opening_question,
            goal="准确猜想并表述该定义或定理的完整条件与结论，不遗漏必要前提．",
            reference=unit.formulation.target_statement,
            hints=unit.formulation.hints,
            public_context=(
                f"已建立的动机背景：\n{unit.motivation.scenario}\n"
                f"核心动机：{unit.motivation.target_insight}"
            ),
            boundary_probes=unit.formulation.boundary_probes,
        )

    ms_idx = min(progress.milestone, total_ms - 1)
    ms = unit.proof.milestones[ms_idx]
    prior_steps = "\n".join(
        f"- 已完成步骤 {i + 1}：{unit.proof.milestones[i].reference_step}"
        for i in range(ms_idx)
    )
    ctx_parts = [
        f"已确立命题：\n{unit.formulation.target_statement}",
    ]
    if prior_steps:
        ctx_parts.append(f"已完成的证明前序步骤：\n{prior_steps}")
    return ActiveStageView(
        unit=unit,
        unit_index=progress.unit,
        total_units=total_units,
        stage=Stage.PROOF,
        milestone_index=ms_idx,
        total_milestones=total_ms,
        prompt_question=ms.opening_question,
        goal=ms.goal,
        reference=ms.reference_step,
        hints=ms.hints,
        public_context="\n\n".join(ctx_parts),
    )


def format_stage_entry(
    plan: DiscoveryPlan, progress: DiscoveryProgress
) -> tuple[str, str]:
    """Return ``(intro_body, question)`` when entering a stage."""
    view = resolve_stage_view(plan, progress)
    if view is None:
        return ("本课全部核心概念与定理的自主探索已完成．", "")
    unit = view.unit
    header = f"**单元 {view.unit_index + 1}/{view.total_units} · {STAGE_LABELS[view.stage]}**"
    if view.stage == Stage.MOTIVATION:
        # Notice: do NOT reveal theorem statement during motivation!
        body = f"{header}\n\n{unit.motivation.scenario}"
        return body, view.prompt_question
    if view.stage == Stage.FORMULATION:
        body = f"{header}（{unit.topic}）"
        return body, view.prompt_question
    step_tag = (
        f"（第 {view.milestone_index + 1}/{view.total_milestones} 步）"
        if view.total_milestones > 1
        else ""
    )
    if view.milestone_index == 0:
        body = f"{header}{step_tag}\n\n命题表述：\n{unit.formulation.target_statement}"
    else:
        body = f"{header}{step_tag}"
    return body, view.prompt_question


def assessment_input(view: ActiveStageView, reply: str) -> str:
    return json.dumps(
        {
            "stage": str(view.stage),
            "question": view.prompt_question,
            "stage_goal": view.goal,
            "reference": view.reference,
            "student_reply": reply,
        },
        ensure_ascii=False,
    )


def parse_assessment_result(raw: str) -> AssessmentResult:
    """Parse structured JSON or single-token verdict from ``teaching_assess``."""
    cleaned = raw.strip()
    if match := _JSON_BLOCK_RE.search(cleaned):
        cleaned = match.group(1).strip()
    if not cleaned.startswith("{"):
        end = cleaned.rfind("}")
        if end > 0:
            pos = cleaned.find("{")
            while 0 <= pos < end:
                candidate = cleaned[pos : end + 1]
                try:
                    json.loads(candidate)
                except ValueError:
                    pos = cleaned.find("{", pos + 1)
                else:
                    cleaned = candidate
                    break
    if cleaned.startswith("{"):
        try:
            payload = json.loads(cleaned)
        except ValueError as exc:
            raise ValueError("未能解析评阅 JSON．请重试．") from exc
        if not isinstance(payload, dict):
            raise ValueError("评阅返回格式有误．请重试．")
        verdict_raw = str(payload.get("verdict") or "").strip().lower()
        verdict = _map_verdict(verdict_raw)
        gap = str(payload.get("gap_or_flaw") or "").strip()
        return AssessmentResult(verdict=verdict, gap_or_flaw=gap)

    # Fallback if a terse model returns bare token
    verdict = _map_verdict(cleaned.lower())
    return AssessmentResult(verdict=verdict, gap_or_flaw="")


def _map_verdict(token: str) -> Verdict:
    aliases = {
        "achieved": Verdict.ACHIEVED,
        "correct": Verdict.ACHIEVED,
        "partial": Verdict.PARTIAL,
        "misconception": Verdict.MISCONCEPTION,
        "incorrect": Verdict.STUCK,
        "stuck": Verdict.STUCK,
        "question": Verdict.QUESTION,
    }
    if token not in aliases:
        raise ValueError(f"未知的评阅结论：{token!r}")
    return aliases[token]


def split_question(text: str) -> tuple[str, str]:
    if text.startswith(QUESTION_MARKER):
        return "", text.removeprefix(QUESTION_MARKER).strip()
    body, marker, question = text.rpartition("\n\n" + QUESTION_MARKER)
    return (body.rstrip(), question.strip()) if marker else (text, "")
