from __future__ import annotations

import json

from plugins.teaching.guide import (
    Assessment,
    Step,
    Unit,
    assess_messages,
    decide,
    parse_assessment,
    parse_diagnostics,
    parse_plan,
    render_plan_markdown,
    tutor_messages,
)

STEP = Step(
    id="s1",
    question="为什么要把求和改写成整点计数？",
    expect="整点计数才能把误差控制住",
    criteria="学生提到整点或取整误差",
    misconceptions=[{"label": "直接算面积", "reply": "面积会丢掉取整误差"}],
    hints=["想一想每一列有多少个整点", "误差来自取整，列数是多少"],
    answer="因为面积近似会把每个 $d$ 的取整误差抹掉。",
)


def plan_payload():
    return {
        "title": "测试课",
        "units": [
            {
                "id": "u1",
                "title": "整点计数",
                "kind": "guided",
                "goal": "理解整点计数",
                "steps": [
                    {
                        "id": "s1",
                        "question": STEP.question,
                        "expect": STEP.expect,
                        "criteria": STEP.criteria,
                        "misconceptions": STEP.misconceptions,
                        "hints": STEP.hints,
                        "answer": STEP.answer,
                    }
                ],
                "restate": "用自己的话说一遍",
            },
            {"id": "u2", "title": "背景", "kind": "brief", "summary": "一段背景"},
            {"id": "u3", "title": "无关内容", "kind": "skip", "reason": "与本章无关"},
        ],
    }


def test_parse_plan_accepts_valid_plan():
    plan, error = parse_plan(json.dumps(plan_payload(), ensure_ascii=False))
    assert error == ""
    assert plan is not None
    assert [unit.kind for unit in plan.units] == ["guided", "brief", "skip"]
    assert plan.units[0].steps[0].answer == STEP.answer


def test_parse_plan_rejects_guided_unit_without_steps():
    payload = plan_payload()
    payload["units"][0]["steps"] = []
    plan, error = parse_plan(json.dumps(payload, ensure_ascii=False))
    assert plan is None
    assert "guided" in error


def test_parse_plan_accepts_fenced_json():
    plan, error = parse_plan(
        "```json\n" + json.dumps(plan_payload(), ensure_ascii=False) + "\n```"
    )
    assert error == ""
    assert plan is not None


def test_parse_plan_rejects_skip_without_reason():
    payload = plan_payload()
    payload["units"][2]["reason"] = ""
    plan, error = parse_plan(json.dumps(payload, ensure_ascii=False))
    assert plan is None
    assert "skip" in error


def test_parse_assessment_defaults_to_stuck():
    assert parse_assessment("not json").verdict == "stuck"
    assert parse_assessment('{"verdict": "correct"}').verdict == "correct"
    parsed = parse_assessment('{"verdict": "misconception", "misconception": 1}')
    assert parsed.misconception == 1


def test_decide_advances_only_on_correct():
    assert decide(STEP, 0, Assessment(verdict="correct")).advance is True
    assert decide(STEP, 0, Assessment(verdict="partial")).kind == "probe"


def test_decide_climbs_hint_ladder_then_reveals():
    first = decide(STEP, 0, Assessment(verdict="stuck"))
    assert first.kind == "hint"
    assert first.hint_level == 0
    last = decide(STEP, len(STEP.hints), Assessment(verdict="stuck"))
    assert last.kind == "reveal"
    assert last.reveal is True


def test_decide_direct_reveals_immediately():
    action = decide(STEP, 0, Assessment(verdict="direct"))
    assert action.kind == "reveal"
    assert action.advance is True


def test_decide_misconception_carries_reply():
    action = decide(STEP, 0, Assessment(verdict="misconception", misconception=0))
    assert action.kind == "correct"
    assert action.misconception["label"] == "直接算面积"


def test_tutor_prompt_hides_answer_until_reveal():
    unit = Unit(id="u1", title="整点计数", kind="guided", goal="目标")
    ask = tutor_messages(action="ask", unit=unit, step=STEP, hint_level=0)
    assert STEP.answer not in ask[1]["content"]
    hint = tutor_messages(action="hint", unit=unit, step=STEP, hint_level=1)
    assert STEP.answer not in hint[1]["content"]
    assert STEP.hints[1] in hint[1]["content"]
    reveal = tutor_messages(action="reveal", unit=unit, step=STEP, hint_level=0)
    assert STEP.answer in reveal[1]["content"]


def test_assess_prompt_includes_criteria_and_student_text():
    messages = assess_messages(
        {"question": STEP.question, "criteria": STEP.criteria}, "我觉得是面积"
    )
    assert STEP.criteria in messages[1]["content"]
    assert "我觉得是面积" in messages[1]["content"]


def test_render_plan_markdown_lists_steps_and_answers():
    plan, _ = parse_plan(json.dumps(plan_payload(), ensure_ascii=False))
    text = render_plan_markdown(plan)
    assert "整点计数" in text
    assert STEP.question in text
    assert STEP.answer in text


def test_parse_diagnostics_requires_items():
    assert parse_diagnostics("{}", 2) == []
    rows = parse_diagnostics(
        '{"items":[{"score":2},{"score":5}]}', 2
    )
    assert [row["score"] for row in rows] == [2, 2]


def test_parse_missing_extracts_items():
    from plugins.teaching.guide import parse_missing

    assert parse_missing('{"missing": []}') == []
    assert parse_missing('```json\n{"missing": ["切比雪夫定理", " "]}```') == [
        "切比雪夫定理"
    ]
    assert parse_missing("nope") == []
