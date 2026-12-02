from __future__ import annotations

import json

from plugins.teaching.guide import Assessment, parse_plan
from plugins.teaching.plugin import TeachingPlugin


def make_plugin(verdict: str, misconception: int = 0):
    plan, _ = parse_plan(
        json.dumps(
            {
                "title": "t",
                "units": [
                    {
                        "id": "u1",
                        "title": "unit",
                        "kind": "guided",
                        "goal": "g",
                        "steps": [
                            {
                                "id": "s1",
                                "question": "q1",
                                "expect": "e1",
                                "criteria": "c1",
                                "misconceptions": [{"label": "m", "reply": "r"}],
                                "hints": ["h1", "h2"],
                                "answer": "a1",
                            },
                            {
                                "id": "s2",
                                "question": "q2",
                                "expect": "e2",
                                "criteria": "c2",
                                "hints": ["h"],
                                "answer": "a2",
                            },
                        ],
                        "restate": "r",
                    }
                ],
            },
            ensure_ascii=False,
        )
    )
    state = {"phase": "teaching", "unit": 0, "step": 0, "hint": 0}
    plugin = TeachingPlugin()
    plugin.settings = type(
        "S",
        (),
        {"get": staticmethod(lambda key, default=None: default)},
    )()
    plugin._state = lambda sid: state
    plugin._save_state = lambda sid, value: state.update(value)
    plugin._current_plan = lambda sid: plan
    plugin._assess = lambda *args, **kwargs: Assessment(
        verdict=verdict, misconception=misconception
    )
    plugin._classify_restate = lambda *args, **kwargs: Assessment(verdict="correct")
    plugin._tutor = lambda sid, session_id, messages: "TUTOR"
    plugin._append = lambda sid, role, text: None
    plugin._emit = lambda sid, message: None
    plugin._conversation_service = lambda: None
    plugin._begin_unit = lambda *args, **kwargs: None
    plugin._complete_unit = lambda *args, **kwargs: None
    plugin._record_mastery = lambda *args, **kwargs: None
    return plugin, state, plan


def test_correct_answer_advances_step():
    plugin, state, _plan = make_plugin("correct")
    plugin._guided_turn("s", "sess", "学生答对了")
    assert state["step"] == 1
    assert state["hint"] == 0


def test_stuck_answer_climbs_hint_without_advancing():
    plugin, state, _plan = make_plugin("stuck")
    plugin._guided_turn("s", "sess", "不会")
    assert state["step"] == 0
    assert state["hint"] == 1


def test_direct_request_reveals_and_advances():
    plugin, state, _plan = make_plugin("direct")
    plugin._guided_turn("s", "sess", "直接讲吧")
    assert state["step"] == 1


def test_partial_answer_keeps_step():
    plugin, state, _plan = make_plugin("partial")
    plugin._guided_turn("s", "sess", "大概是这样")
    assert state["step"] == 0
    assert state["hint"] == 0


def test_misconception_keeps_step():
    plugin, state, _plan = make_plugin("misconception", misconception=0)
    plugin._guided_turn("s", "sess", "面积差不多就行")
    assert state["step"] == 0
    assert state["hint"] == 0


class FakeAgent:
    def __init__(self):
        self.prompts = []
        self._sessions = {}

    def create_session(self, name, role, system_prompt, tools, workspace):
        import uuid

        session = type("S", (), {"id": uuid.uuid4().hex, "role": role, "model": "fake"})()
        self._sessions[session.id] = session
        return session

    def run(self, session_id, prompt):
        from core.agent_types import AgentRunResult

        role = self._sessions[session_id].role
        self.prompts.append((role, prompt))
        if role == "teaching_assess":
            return AgentRunResult(session_id=session_id, final_message='{"verdict":"correct","confidence":0.9}')
        return AgentRunResult(session_id=session_id, final_message="TUTOR REPLY")

    def get_session(self, session_id):
        return self._sessions.get(session_id)

    def close(self, session_id):
        pass


def test_guided_turn_hides_answer_from_tutor_prompt():
    plugin, state, plan = make_plugin("correct")
    agent = FakeAgent()
    plugin.agent = agent
    from types import SimpleNamespace

    plugin.ctx = SimpleNamespace(service=lambda name: None)
    # Use the real assessment/tutor path instead of the stubs.
    plugin._assess = TeachingPlugin._assess.__get__(plugin)
    plugin._tutor = TeachingPlugin._tutor.__get__(plugin)
    plugin._recent = lambda sid, limit=6: []
    plugin._unit_extra = lambda sid, unit: {}

    plugin._guided_turn("s", "sess", "整点计数")

    tutor_prompts = [prompt for role, prompt in agent.prompts if role == "teaching_tutor"]
    assert tutor_prompts, agent.prompts
    assert "a1" not in tutor_prompts[0]
    assert "q2" in tutor_prompts[0]
    assert state["step"] == 1


def test_ensure_plan_repairs_invalid_json(tmp_path):
    plugin, state, plan = make_plugin("correct")
    plugin.ctx = type("C", (), {"data_dir": tmp_path})()
    teaching_dir = tmp_path / "sessions" / "s" / "teaching"
    teaching_dir.mkdir(parents=True)
    plugin._dir = lambda sid: teaching_dir
    (teaching_dir / "plan.json").write_text("not json", encoding="utf-8")

    calls = []

    def fake_run(sid, session_id, prompt):
        calls.append(prompt)
        (teaching_dir / "plan.json").write_text(
            json.dumps(
                {
                    "title": "t",
                    "units": [
                        {
                            "id": "u1",
                            "title": "unit",
                            "kind": "guided",
                            "steps": [
                                {
                                    "id": "s1",
                                    "question": "q",
                                    "hints": ["h"],
                                    "answer": "a",
                                }
                            ],
                            "restate": "r",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        return None

    plugin._run_agent = fake_run
    parsed, error = plugin._ensure_plan("s", "sess")
    assert parsed is not None, error
    assert calls and "plan.json 不合格" in calls[0]


def test_start_after_plan_asks_designed_diagnostics(tmp_path):
    plugin, state, plan = make_plugin("correct")
    plugin.ctx = type("C", (), {"data_dir": tmp_path, "service": lambda self, n: None})()
    plugin.settings = type(
        "S", (), {"get": lambda self, key, default=None: True}
    )()
    emitted = []
    plugin._append = lambda sid, role, text: emitted.append((role, text))
    plugin._begin_teaching = lambda *args, **kwargs: emitted.append(("begin", ""))
    units = plan.units[0]
    units.prerequisites = [
        {
            "method": "双曲求和法",
            "question": "说说双曲求和法的核心想法",
            "expect": "分割、对称、容斥",
            "branches": {"known": "带过", "unknown": "先补"},
        }
    ]
    plugin._start_after_plan("s", "sess", plan)
    assert state["phase"] == "diagnostics"
    assert any("双曲求和法" in text for role, text in emitted if role == "assistant")


def test_generate_uses_llm_service_and_records_cost(tmp_path):
    from types import SimpleNamespace

    from core.agent_types import IpcMethod

    class FakeLLM:
        def __init__(self):
            self.calls = []

        def call(self, method, **params):
            self.calls.append((method, params))
            return {
                "content": "下一问",
                "model": "fake",
                "usage": {"input": 1000, "output": 100},
            }

    ledger = type("L", (), {"records": [], "record": lambda self, *a, **k: self.records.append((a, k))})()
    llm = FakeLLM()
    services = {"llm": llm, "cost": ledger}
    plugin, _state, _plan = make_plugin("correct")
    plugin.ctx = SimpleNamespace(service=lambda name: services.get(name))
    text = plugin._generate("s", role="teaching_tutor", system="sys", prompt="ask")
    assert text == "下一问"
    assert llm.calls[0][0] == IpcMethod.GENERATE
    assert ledger.records


def test_prepare_appends_schema_and_emits_failure_to_conversation(tmp_path):
    from types import SimpleNamespace

    prompts_seen: list[str] = []
    appended: list[tuple[str, str, str]] = []
    deleted: list[str] = []

    class FakeConv:
        def messages(self):
            return [{"role": "system", "text": "调用工具 `read`"}]

    class FakeConvService:
        def get(self, cid):
            return FakeConv() if cid == "c1" else None

        def append(self, cid, role, text):
            appended.append((cid, role, text))

        def delete(self, cid):
            deleted.append(cid)

    class FakeAgent:
        def create_session(self, **kwargs):
            return SimpleNamespace(id="sess-1")

    plugin = TeachingPlugin()
    state = {"conversation_id": "c1", "phase": "idle"}
    plugin._state = lambda sid: dict(state)
    plugin._save_state = lambda sid, new: state.update(new)
    plugin._dir = lambda sid: tmp_path / sid
    plugin._append = lambda sid, role, text: None
    plugin._run_agent = lambda sid, session_id, prompt: prompts_seen.append(prompt)
    plugin.settings = {"teaching.plan_prompt": "只写 plan.md，没有提到 json"}
    plugin.agent = FakeAgent()
    plugin.ctx = SimpleNamespace(
        agent=FakeAgent(),
        service=lambda name: FakeConvService() if name == "conversation" else None,
        ui=SimpleNamespace(refresh=lambda *a, **k: None),
    )

    plugin._prepare("s1", {}, tmp_path / "s1" / "plan.md", "sys")

    assert state["phase"] == "failed"
    assert not deleted
    assert any("plan.json" in p and '"units"' in p for p in prompts_seen)
    assert len(prompts_seen) == 3  # 1 initial + 2 _ensure_plan retries
    assert any(cid == "c1" and role == "system" and "准备失败：" in text for cid, role, text in appended)
