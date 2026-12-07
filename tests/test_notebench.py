from __future__ import annotations

import json

import httpx2

from benchmarks.notebench import (
    JudgeClient,
    NoteTriplet,
    evaluate_case,
    evaluate_l0,
    evaluate_l1,
    evaluate_l2_pairwise,
    load_builtin_cases,
)


def test_l0_static_gate_passes_clean_notes_and_catches_all_violation_classes():
    clean = NoteTriplet(
        knowledge=(
            "# 完整笔记：知识\n\n"
            "## 一致收敛\n\n"
            "设函数列 $f_n$ 定义在区间 $D$ 上[^mtest-repair]．若满足\n\n"
            "$$\n"
            "\\lim_{n \\to \\infty} \\sup_{x \\in D} |f_n(x) - f(x)| = 0\n"
            "$$\n\n"
            "则称一致收敛．{+由柯西准则立得充分性+}．\n\n"
            "::: fill\n"
            "补充证明细节：对任意 $\\varepsilon > 0$ 取公共正整数 $N$．\n"
            ":::\n\n"
            "[^mtest-repair]: 原转写误作「判别发」，已据上下文更正．\n"
        ),
        gossip="# 完整笔记：闲话与分享\n\n深秋骑车注意添衣．\n",
        notice="# 完整笔记：通知\n\n- 周四提交作业．\n",
    )
    clean_report = evaluate_l0(clean, supplement_level="none")
    assert clean_report.passed is True
    assert clean_report.stc_errors == 0
    assert clean_report.score >= 0.95

    broken = NoteTriplet(
        knowledge=(
            "# 完整笔记：知识\n\n"
            "使用了禁止公式 \\[ x = 1 \\] 以及未闭合 $y = 2。\n\n"
            "$$\n"
            "a = 1\n\n"
            "b = 2\n"
            "$$\n\n"
            "嵌套标记 {+ 外层 {+ 内层 +} +}．引用孤立脚注 [^1] 与 [^missing]．\n\n"
            "::: extra\n"
            "违规课外延伸．\n"
            ":::\n\n"
            "[^1]: 数字编号脚注．\n"
            "[^unused]: 未被正文引用的脚注．\n"
        ),
        gossip="# 完整笔记：闲话与分享\n",
        notice="# 完整笔记：通知\n",
    )
    broken_report = evaluate_l0(broken, supplement_level="none")
    assert broken_report.passed is False
    joined = "\n".join(broken_report.violations)
    assert "禁止的" in joined
    assert "未闭合配对" in joined
    assert "内部存在空行" in joined
    assert "嵌套" in joined
    assert "禁止输出 ::: extra" in joined
    assert "未定义的脚注 [^missing]" in joined
    assert "孤立脚注 [^unused]" in joined
    assert "纯数字顺序编号" in joined
    assert broken_report.stc_errors >= 1


def test_l1_decomposed_aku_judge_and_l2_position_swap_bias_neutralization():
    cases = load_builtin_cases()
    assert len(cases) >= 2
    case = next(c for c in cases if c.case_id == "real_analysis_uniform_convergence")
    assert case.baseline is not None
    assert len(case.mock_learning) == 2

    def fake_l1(_messages):
        return json.dumps(
            {
                "aku_results": [
                    {
                        "id": "aku_uniform_def",
                        "covered": True,
                        "conditions_preserved": True,
                    },
                    {"id": "aku_m_test", "covered": True, "conditions_preserved": True},
                    # Covered theorem, but dropped finite closed interval condition!
                    {
                        "id": "aku_termwise_int",
                        "covered": True,
                        "conditions_preserved": False,
                    },
                    {
                        "id": "aku_example",
                        "covered": True,
                        "conditions_preserved": True,
                    },
                ],
                "repairs": [
                    {"id": "rep_asr_mtest", "fixed": True},
                    {"id": "rep_vlm_gap", "fixed": False},
                ],
                "faithfulness_score": 0.9,
                "hallucinations": [],
                "notice_and_routing_score": 1.0,
                "learning_adaptation_score": 0.95,
                "summary": "除逐项积分漏写有限闭区间外整体准确，且对分部积分做了合理精简．",
            },
            ensure_ascii=False,
        )

    l1 = evaluate_l1(case, case.baseline, fake_l1)
    assert l1.aku_recall == 1.0
    assert l1.condition_fidelity == 0.75
    assert l1.repair_accuracy == 0.5
    assert 0.80 <= l1.score <= 0.92

    # Case 1: Position-consistent win (Candidate=A wins forward, Candidate=B wins swapped)
    calls = 0

    def consistent_arena(_messages):
        nonlocal calls
        calls += 1
        pick = "A" if calls == 1 else "B"
        return json.dumps(
            {
                "restructuring": pick,
                "notation_consistency": pick,
                "conciseness_and_clarity": pick,
                "overall": pick,
                "rationale": "逻辑重组更清晰．",
            },
            ensure_ascii=False,
        )

    arena_win = evaluate_l2_pairwise(
        case, case.baseline, case.baseline, consistent_arena
    )
    assert arena_win.winner == "candidate"
    assert arena_win.position_consistent is True
    assert arena_win.dimension_winners["restructuring"] == "candidate"

    # Case 2: Position-biased judge always picks "A" -> neutralized to "tie"!
    def biased_arena(_messages):
        return json.dumps(
            {
                "restructuring": "A",
                "notation_consistency": "A",
                "conciseness_and_clarity": "A",
                "overall": "A",
                "rationale": "偏好第一个位置．",
            },
            ensure_ascii=False,
        )

    arena_tie = evaluate_l2_pairwise(case, case.baseline, case.baseline, biased_arena)
    assert arena_tie.winner == "tie"
    assert arena_tie.position_consistent is False


def test_judge_client_and_orchestrator(monkeypatch):
    cases = load_builtin_cases()
    case = cases[0]
    seen_headers = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_headers.update(dict(request.headers))
        body = json.loads(request.content)
        sys_prompt = body["messages"][0]["content"]
        if "Pairwise Arena" in sys_prompt:
            return httpx2.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "restructuring": "tie",
                                        "notation_consistency": "tie",
                                        "conciseness_and_clarity": "tie",
                                        "overall": "tie",
                                        "rationale": "旗鼓相当．",
                                    }
                                )
                            }
                        }
                    ]
                },
            )
        return httpx2.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "aku_results": [
                                        {
                                            "id": u.id,
                                            "covered": True,
                                            "conditions_preserved": True,
                                        }
                                        for u in case.checklist.core_units
                                    ],
                                    "repairs": [
                                        {"id": r.id, "fixed": True}
                                        for r in case.checklist.corrupted_repairs
                                    ],
                                    "faithfulness_score": 1.0,
                                    "hallucinations": [],
                                    "notice_and_routing_score": 1.0,
                                    "learning_adaptation_score": 1.0,
                                    "summary": "满分通过．",
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = JudgeClient(
        base_url="https://models.sjtu.edu.cn/api/v1",
        api_key="test-key",
        model="deepseek-chat",
        transport=httpx2.MockTransport(handler),
    )
    try:
        assert case.baseline is not None
        result = evaluate_case(case, case.baseline, complete_fn=client.complete)
    finally:
        client.close()

    assert "google-agent" in seen_headers.get("user-agent", "").lower()
    assert result.l1 is not None and result.l1.score == 1.0
    assert result.l2 is not None and result.l2.winner == "tie"
    assert 0.85 <= result.overall_score <= 1.0
