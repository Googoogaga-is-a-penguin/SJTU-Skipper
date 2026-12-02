"""Guided-teaching plan schema, assessment parsing, and turn decisions.

The model never decides whether to move on or to reveal an answer: it only
grades the student's reply and speaks the line the controller asks for.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

VERDICTS = {
    "correct",
    "partial",
    "misconception",
    "stuck",
    "off_topic",
    "direct",
    "skip",
}

PLAN_SCHEMA = r"""{
  "title": "本节课标题",
  "units": [
    {
      "id": "u1",
      "title": "单元标题",
      "kind": "guided | brief | skip",
      "goal": "这个单元要让学生自己得出的核心结论",
      "summary": "brief 单元要讲的内容；guided 可省略",
      "reason": "skip 单元跳过的理由；其他可省略",
      "prerequisites": [
        {
          "method": "前置方法名",
          "question": "诊断简答题，问思路，不要让学生做冗长计算",
          "expect": "什么样的回答算掌握了这个方法",
          "branches": {
            "known": "已掌握时如何带过，例如一个回忆性问题",
            "unknown": "未掌握时如何先补这个方法"
          }
        }
      ],
      "steps": [
        {
          "id": "s1",
          "question": "引导问题，只问一件事",
          "expect": "学生应该自己得出的关键观察",
          "criteria": "判断学生是否答到的标准",
          "misconceptions": [
            {"label": "常见误解", "reply": "针对这个误解的纠正方向"}
          ],
          "hints": ["最低层级的提示", "更具体的提示", "几乎给出答案的提示"],
          "answer": "这一步的完整解答，只有提示用尽或学生要求时才给"
        }
      ],
      "restate": "本单元结束时让学生用自己的话复述的问题"
    }
  ]
}"""

PLAN_INSTRUCTIONS = r"""请先完成准备，然后写出教案文件 plan.json（严格 JSON，不要代码围栏）和给人看的 plan.md。

## 划分单元

- 通读全部材料，按教学内容自己划分单元，不要照抄原文标题，也不要按行数平均切分。
- 每个单元必须有一个可以引导学生自己推出来的结论，或者明确标为 brief（背景、只有结论、无法推导）或 skip（与本节无关、来源完全无法理解）。
- 必须覆盖整节课：每个知识块都要落在某个单元里；标为 skip 的必须在 reason 里写明理由。
- 单元数量按内容定，不要为了凑数拆分。

## 写引导步骤

- 从抽象问题入手：为什么需要、如何想到、如何推导，而不是套用步骤。
- 每一步只问一个问题，学生应该能自己说出来；问题里不能包含答案。
- hints 至少 2 条，从"看哪里"到"几乎给答案"，逐级具体。
- answer 只在提示用尽或学生明确要求直接讲时使用。
- misconceptions 写这一节课学生最可能犯的错误，reply 写纠正方向，不要直接给答案。
- prerequisites 只写真正会卡住本单元的先行方法；每个配一道简答诊断题和已掌握/未掌握两条分支。
- brief 单元写 summary，最多问一个检查问题；不需要 steps。
- 不确定的内容不要编造，在 summary 里注明来源不确定。

## 输出

1. 用 write 保存 plan.json，内容符合下面的 schema。
2. 用 write 保存 plan.md：把单元、步骤、问题、提示、检查标准写成人能读的 Markdown。
3. 不要开始讲课，也不要把教案全文输出给学生。

## plan.json schema

""" + PLAN_SCHEMA


ASSESS_SYSTEM = r"""你是判卷老师，只判断学生刚才的回答，不教学、不写解释性长文。

只输出一个 JSON 对象，不要代码围栏，不要其他文字：

{"verdict": "correct | partial | misconception | stuck | off_topic | direct | skip",
 "misconception": 0,
 "confidence": 0.0,
 "note": "一句话说明判断依据"}

判定标准：

- correct：学生自己说出了这一步的关键观察，即使措辞不严谨、有小的计算笔误也算答到。
- partial：方向对但没说完，或只答到一半。
- misconception：学生的回答对应 misconceptions 里的某一条；misconception 填它的下标（从 0 开始）。
- stuck：学生表示不会、没有思路，或答非所问。
- off_topic：学生在问与本步无关的问题。
- direct：学生明确要求直接讲、给答案、跳过引导。
- skip：学生要求跳过整个单元或结束本节。

confidence 表示你对判断的把握，0 到 1。拿不准时给 stuck 或 partial，不要给 correct。"""


TUTOR_SYSTEM = r"""你是这门课的交互式教学助教。你在引导一名学生自己思考，而不是替他思考。

## 硬性要求

- 每次只做当前动作要求的一件事，说完就停。
- 不主动给出当前步骤的答案；只有动作是「给出答案」时才给。
- 不要一次问多个问题，不要连续盘问。
- 学生答对时简短确认，然后立刻提出下一步的问题。
- 学生卡住时按给定提示说话，不要跳级，也不要顺便把答案讲完。
- 用 Markdown；行内公式用 $...$，行间公式用 $$...$$，定界符各占一行。
- 不编造课程内容；不确定处说明。

## 风格

- 从抽象问题入手，重点是何为需要、如何想到、如何推导。
- 例子优先用课堂材料里的例子或抽象例子，不让学生做无意义计算。
- 回应要短，一般不超过 150 字；需要写公式时可以放宽。"""


DIAGNOSTIC_SYSTEM = r"""你在批改几道学情诊断简答题。只输出 JSON，不要代码围栏：

{"items": [{"index": 0, "score": 0, "note": "一句话依据"}]}

score：2 = 说清了方法的核心想法；1 = 有印象但说不完整；0 = 不会或答错。
按题目顺序输出，数量与题目一致。不要因为措辞不严谨扣分。"""


COVERAGE_SYSTEM = r"""你是课程内容检查员。你的任务只有一个：找出笔记里有、但教案完全没有安排的知识内容。

- 通读工作区里的全部材料，再读 plan.json。
- 只报告"完全没被任何单元覆盖"的知识块（定义、定理、方法、重要例子）。
- 已经被 brief 或 skip 单元处理的内容不算遗漏；skip 的理由明显不成立时要报告。
- 不要评价教案好坏，不要提教学建议，不要重复 plan 已有的内容。
- 只输出 JSON，不要代码围栏：

{"missing": ["遗漏内容 1", "遗漏内容 2"]}

没有遗漏就输出 {"missing": []}。"""


def parse_missing(text: str) -> list[str]:
    data = _parse_json_object(text) or {}
    rows = data.get("missing")
    if not isinstance(rows, list):
        return []
    return [str(row).strip() for row in rows if str(row).strip()]


@dataclass
class Step:
    id: str
    question: str
    expect: str = ""
    criteria: str = ""
    misconceptions: list[dict[str, str]] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    answer: str = ""


@dataclass
class Unit:
    id: str
    title: str
    kind: str = "guided"
    goal: str = ""
    summary: str = ""
    reason: str = ""
    prerequisites: list[dict[str, Any]] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    restate: str = ""


@dataclass
class Plan:
    title: str
    units: list[Unit]

    def guided_units(self) -> list[Unit]:
        return [unit for unit in self.units if unit.kind == "guided"]


def _as_text(value: Any) -> str:
    return str(value or "").strip()


def _parse_json_object(text: str) -> dict[str, Any] | None:
    text = (text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            return None
    return None


def parse_plan(text: str) -> tuple[Plan | None, str]:
    """Parse and validate a plan. Returns ``(plan, error)``."""

    data = _parse_json_object(text)
    if data is None:
        return None, "plan.json 不是合法的 JSON 对象"
    units_raw = data.get("units")
    if not isinstance(units_raw, list) or not units_raw:
        return None, "plan.json 缺少非空的 units 列表"
    units: list[Unit] = []
    for index, raw in enumerate(units_raw):
        if not isinstance(raw, Mapping):
            return None, f"units[{index}] 不是对象"
        kind = _as_text(raw.get("kind")) or "guided"
        if kind not in ("guided", "brief", "skip"):
            return None, f"units[{index}].kind 必须是 guided/brief/skip"
        unit = Unit(
            id=_as_text(raw.get("id")) or f"u{index + 1}",
            title=_as_text(raw.get("title")) or f"单元 {index + 1}",
            kind=kind,
            goal=_as_text(raw.get("goal")),
            summary=_as_text(raw.get("summary")),
            reason=_as_text(raw.get("reason")),
            prerequisites=[
                dict(item)
                for item in (raw.get("prerequisites") or [])
                if isinstance(item, Mapping)
            ],
            restate=_as_text(raw.get("restate")),
        )
        steps_raw = raw.get("steps") or []
        if not isinstance(steps_raw, list):
            return None, f"units[{index}].steps 必须是列表"
        for step_index, step_raw in enumerate(steps_raw):
            if not isinstance(step_raw, Mapping):
                return None, f"units[{index}].steps[{step_index}] 不是对象"
            step = Step(
                id=_as_text(step_raw.get("id")) or f"s{step_index + 1}",
                question=_as_text(step_raw.get("question")),
                expect=_as_text(step_raw.get("expect")),
                criteria=_as_text(step_raw.get("criteria")),
                misconceptions=[
                    {
                        "label": _as_text(item.get("label")),
                        "reply": _as_text(item.get("reply")),
                    }
                    for item in (step_raw.get("misconceptions") or [])
                    if isinstance(item, Mapping)
                ],
                hints=[
                    _as_text(item)
                    for item in (step_raw.get("hints") or [])
                    if _as_text(item)
                ],
                answer=_as_text(step_raw.get("answer")),
            )
            if not step.question:
                return None, f"units[{index}].steps[{step_index}] 缺少 question"
            if not step.answer:
                return None, f"units[{index}].steps[{step_index}] 缺少 answer"
            if len(step.hints) < 1:
                return None, f"units[{index}].steps[{step_index}] 至少需要 1 条提示"
            unit.steps.append(step)
        if kind == "guided":
            if not unit.steps:
                return None, f"units[{index}] 是 guided 但没有任何 steps"
            if not unit.restate:
                return None, f"units[{index}] 缺少 restate 复述检查"
        elif kind == "brief" and not unit.summary:
            return None, f"units[{index}] 是 brief 但缺少 summary"
        elif kind == "skip" and not unit.reason:
            return None, f"units[{index}] 是 skip 但缺少 reason"
        units.append(unit)
    if not any(unit.kind == "guided" for unit in units):
        return None, "至少需要一个 guided 单元"
    return Plan(title=_as_text(data.get("title")) or "教案", units=units), ""


def render_plan_markdown(plan: Plan) -> str:
    lines = [f"# {plan.title}", ""]
    for index, unit in enumerate(plan.units, 1):
        lines.append(f"## {index}. {unit.title}（{unit.kind}）")
        lines.append("")
        if unit.goal:
            lines.append(f"目标：{unit.goal}")
            lines.append("")
        if unit.summary:
            lines.append(unit.summary)
            lines.append("")
        if unit.reason:
            lines.append(f"跳过理由：{unit.reason}")
            lines.append("")
        for step_index, step in enumerate(unit.steps, 1):
            lines.append(f"### 第 {step_index} 步")
            lines.append("")
            lines.append(f"问题：{step.question}")
            lines.append("")
            if step.expect:
                lines.append(f"期望学生得到：{step.expect}")
                lines.append("")
            if step.hints:
                lines.append("提示：")
                lines.extend(f"- {hint}" for hint in step.hints)
                lines.append("")
            lines.append(f"答案：{step.answer}")
            lines.append("")
        if unit.restate:
            lines.append(f"复述检查：{unit.restate}")
            lines.append("")
        for prerequisite in unit.prerequisites:
            lines.append(f"前置方法：{_as_text(prerequisite.get('method'))}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


@dataclass
class Assessment:
    verdict: str = "stuck"
    misconception: int = 0
    confidence: float = 0.0
    note: str = ""


def parse_assessment(text: str) -> Assessment:
    data = _parse_json_object(text) or {}
    verdict = _as_text(data.get("verdict")) or "stuck"
    if verdict not in VERDICTS:
        verdict = "stuck"
    try:
        misconception = int(data.get("misconception") or 0)
    except (TypeError, ValueError):
        misconception = 0
    try:
        confidence = float(data.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    return Assessment(
        verdict=verdict,
        misconception=max(0, misconception),
        confidence=max(0.0, min(1.0, confidence)),
        note=_as_text(data.get("note")),
    )


def assess_messages(
    step_context: Mapping[str, Any],
    student_text: str,
    *,
    recent: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    lines = []
    for item in recent or []:
        role = "学生" if item.get("role") == "user" else "助教"
        lines.append(f"{role}：{item.get('text', '')}")
    body = (
        "当前步骤：\n"
        + json.dumps(step_context, ensure_ascii=False, indent=2)
        + "\n\n最近的对话：\n"
        + ("\n".join(lines) if lines else "（无）")
        + "\n\n学生刚才的回答：\n"
        + student_text
    )
    return [
        {"role": "system", "content": ASSESS_SYSTEM},
        {"role": "user", "content": body},
    ]


def step_context(step: Step, hint_level: int) -> dict[str, Any]:
    return {
        "question": step.question,
        "expect": step.expect,
        "criteria": step.criteria,
        "misconceptions": step.misconceptions,
        "hints": step.hints,
        "hint_level": hint_level,
    }


@dataclass
class Action:
    kind: str
    hint_level: int = 0
    misconception: dict[str, str] | None = None
    reveal: bool = False
    advance: bool = False
    note: str = ""


def decide(
    step: Step,
    hint_level: int,
    assessment: Assessment,
) -> Action:
    """Map a graded reply to the next teaching action.

    The controller owns this table; the tutor only speaks the chosen action.
    """

    verdict = assessment.verdict
    if verdict == "correct":
        return Action(kind="advance", advance=True)
    if verdict == "partial":
        return Action(kind="probe")
    if verdict == "misconception":
        index = assessment.misconception
        misconception = (
            step.misconceptions[index]
            if 0 <= index < len(step.misconceptions)
            else None
        )
        return Action(kind="correct", misconception=misconception)
    if verdict == "off_topic":
        return Action(kind="steer")
    if verdict == "direct":
        return Action(kind="reveal", reveal=True, advance=True)
    if verdict == "skip":
        return Action(kind="skip_unit")
    # stuck
    if hint_level < len(step.hints):
        # ``hint_level`` is the number of hints already given; hand out the
        # next one at that index.
        return Action(kind="hint", hint_level=hint_level)
    return Action(kind="reveal", reveal=True, advance=True)


ACTION_INSTRUCTIONS = {
    "ask": "提出当前步骤的问题，只问这一件事，不要提示，不要给答案。",
    "probe": "学生的回答方向对但没说完。指出方向对，请他把剩下的一步补完；不要替他补。",
    "hint": "学生卡住了。只说出给定的这一级提示，然后请他接着想；不要给答案，不要跳到更高级提示。",
    "correct": "学生的回答是常见误解。针对这个误解纠正思路，把他引回正确方向；不要直接给答案。",
    "steer": "学生偏题了。简短回应，然后把他带回当前问题。",
    "reveal": "给出这一步的完整答案，讲清为什么；讲完停在这里，不要顺便讲下一步的问题。",
    "advance": "学生的回答正确。简短确认他答到了什么，然后提出下一步的问题。",
    "brief": "用给定的概要讲这个单元，最多问一个检查问题，然后结束这个单元。",
    "restate": "请学生用自己的话复述本单元的核心思路；只提这个问题。",
    "restate_done": "学生的复述正确。简短确认后，告诉学生本单元结束，下一步会去哪里（如果还有）。",
    "done": "本节课已经结束。简短总结，并告诉学生可以继续追问或下一节再学。",
}


def tutor_messages(
    *,
    action: str,
    unit: Unit,
    step: Step | None,
    hint_level: int,
    extra: Mapping[str, Any] | None = None,
    next_step: Step | None = None,
    recent: list[dict[str, str]] | None = None,
    system: str = TUTOR_SYSTEM,
) -> list[dict[str, Any]]:
    """Build the tutor prompt without exposing answers unless revealing."""

    extra = dict(extra or {})
    parts = [
        f"当前动作：{ACTION_INSTRUCTIONS.get(action, action)}",
        f"单元：{unit.title}",
    ]
    if unit.goal:
        parts.append(f"单元目标（不要直接念给学生）：{unit.goal}")
    if step is not None:
        parts.append(f"当前问题：{step.question}")
        if action == "hint":
            hints = step.hints
            hint = hints[hint_level] if 0 <= hint_level < len(hints) else ""
            parts.append(f"这一级提示（原样给出核心内容）：{hint}")
            parts.append(f"当前是第 {hint_level + 1} 级提示，共 {len(hints)} 级。")
        if action == "correct" and extra.get("misconception"):
            misconception = extra["misconception"]
            parts.append(f"学生的误解：{misconception.get('label', '')}")
            parts.append(f"纠正方向：{misconception.get('reply', '')}")
        if action in ("reveal", "restate_done", "advance"):
            if action == "reveal":
                parts.append(f"本步答案：{step.answer}")
            if next_step is not None and action == "advance":
                parts.append(f"下一步的问题：{next_step.question}")
    if action in ("brief", "restate") and unit.summary:
        parts.append(f"单元概要让：{unit.summary}")
    if action == "restate" and unit.restate:
        parts.append(f"复述问题：{unit.restate}")
    if action == "done":
        parts.append("本节课内容已经讲完。")
    if extra.get("student"):
        parts.append(f"学生刚才说：{extra['student']}")
    lines = []
    for item in recent or []:
        role = "学生" if item.get("role") == "user" else "助教"
        lines.append(f"{role}：{item.get('text', '')}")
    if lines:
        parts.append("最近的对话：\n" + "\n".join(lines))
    return [
        {"role": "system", "content": system or TUTOR_SYSTEM},
        {"role": "user", "content": "\n\n".join(parts)},
    ]


def diagnostic_prompt(items: list[dict[str, Any]]) -> str:
    lines = ["开始之前，先确认几个先行方法。每道题说思路即可，不用算：", ""]
    for index, item in enumerate(items, 1):
        lines.append(f"{index}. {item.get('question', '')}")
    return "\n".join(lines)


def diagnostics_messages(items: list[dict[str, Any]], reply: str) -> list[dict[str, Any]]:
    body = json.dumps(
        [
            {
                "index": index,
                "method": item.get("method", ""),
                "question": item.get("question", ""),
                "expect": item.get("expect", ""),
            }
            for index, item in enumerate(items)
        ],
        ensure_ascii=False,
        indent=2,
    )
    return [
        {"role": "system", "content": DIAGNOSTIC_SYSTEM},
        {"role": "user", "content": "题目：\n" + body + "\n\n学生的回答：\n" + reply},
    ]


def parse_diagnostics(text: str, count: int) -> list[dict[str, Any]]:
    data = _parse_json_object(text) or {}
    rows = data.get("items")
    if not isinstance(rows, list):
        return []
    parsed: list[dict[str, Any]] = []
    for index in range(count):
        raw = rows[index] if index < len(rows) and isinstance(rows[index], Mapping) else {}
        try:
            score = int(raw.get("score") or 0)
        except (TypeError, ValueError):
            score = 0
        parsed.append(
            {
                "index": index,
                "score": max(0, min(2, score)),
                "note": _as_text(raw.get("note")),
            }
        )
    return parsed


__all__ = [
    "Action",
    "Assessment",
    "COVERAGE_SYSTEM",
    "PLAN_INSTRUCTIONS",
    "PLAN_SCHEMA",
    "Plan",
    "Step",
    "TUTOR_SYSTEM",
    "Unit",
    "assess_messages",
    "decide",
    "diagnostic_prompt",
    "diagnostics_messages",
    "parse_assessment",
    "parse_diagnostics",
    "parse_missing",
    "parse_plan",
    "render_plan_markdown",
    "step_context",
    "tutor_messages",
]
