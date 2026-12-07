from __future__ import annotations

import json
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from bs4 import BeautifulSoup

from config import load_config
from core.agent_types import (
    AgentEventType,
    ExecutionBlockKind,
    ExecutionBlockStatus,
    ExecutionStatus,
    IpcMethod,
)
from core.navigation import Navigation, navigation_scope
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.conversation import ConversationPlugin
from plugins.learning import LearningPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin
from plugins.teaching import TeachingPlugin
from plugins.teaching.guide import parse_discovery_plan, render_plan_markdown
from test_agent import CallbackRuntime, StubLLMPlugin


SAMPLE_PLAN = {
    "title": "一致收敛与极限交换",
    "overview": "通过函数列反例引出一致收敛，引导自主猜想定义并证明连续性保持定理．",
    "units": [
        {
            "id": "u1",
            "topic": "Uniform convergence (一致收敛)",
            "kind": "definition",
            "prerequisites": ["Pointwise convergence (逐点收敛)"],
            "brief": False,
            "motivation": {
                "scenario": "考察区间 $[0, 1]$ 上的连续函数列 $f_n(x) = x^n$，逐点求极限后在 $x=1$ 处发生了跳跃间断．",
                "opening_question": "为什么每一项都连续，逐点极限却在 $x=1$ 附近破坏了连续性？不同点 $x$ 的收敛速度有什么差异？",
                "target_insight": "逐点收敛中 $N(\\varepsilon, x)$ 依赖 $x$，越靠近 $1$ 收敛越慢，缺少与 $x$ 无关的统一控制．",
                "hints": [
                    "令 $\\varepsilon = 1/2$，比较 $x=0.5$ 与 $x=0.99$ 所需的最小 $N$．",
                    "思考是否存在一个同时适用于所有 $x \\in [0, 1)$ 的 $N$．",
                ],
            },
            "formulation": {
                "opening_question": "如果要消除这种依赖位置的速度差异，你会如何用 $\\varepsilon$-$N$ 量词顺序定义这种更强的收敛？",
                "target_statement": "对任意 $\\varepsilon > 0$，存在 $N \\in \\mathbb{N}$，使得当 $n > N$ 时，对所有 $x \\in D$ 恒有 $|f_n(x) - f(x)| < \\varepsilon$．",
                "boundary_probes": [
                    "把『对所有 $x$』放在『存在 $N$』前面和后面有什么区别？"
                ],
                "hints": [
                    "注意存在量词 $N$ 与全称量词 $x$ 的先后次序．",
                    "$N$ 只允许依赖 $\\varepsilon$，不能依赖 $x$．",
                ],
            },
            "proof": {
                "milestones": [
                    {
                        "goal": "用上确界范数等价刻画一致收敛并判别 $x^n$ 在 $[0, 1]$ 上不一致收敛．",
                        "opening_question": "按你刚给出的定义，怎样用 $\\sup_{x \\in [0,1]} |x^n - f(x)|$ 严格验证 $f_n(x)=x^n$ 不满足该条件？",
                        "hints": ["计算区间 $[0, 1)$ 上 $x^n$ 的上确界．"],
                        "reference_step": "在 $[0, 1)$ 上 $\\sup |x^n - 0| = 1 \\not\\to 0$，故不一致收敛．",
                    }
                ],
                "reference_proof": "等价于 $\\lim_{n \\to \\infty} \\sup_{x \\in [0,1]} |f_n(x) - f(x)| = 0$，而 $\\sup_{x \\in [0,1)} x^n = 1$，故不一致收敛．",
            },
        },
        {
            "id": "u2",
            "topic": "Uniform limit of continuous functions (一致收敛极限的连续性)",
            "kind": "theorem",
            "prerequisites": ["Triangle inequality (三角不等式)"],
            "brief": False,
            "motivation": {
                "scenario": "已知一致收敛排除了局部无限滞后现象，现在回到连续函数列 $f_n \\rightrightarrows f$．",
                "opening_question": "要控制 $|f(x) - f(x_0)|$，直觉上我们可以借助哪项中间桥梁函数 $f_n$？",
                "target_insight": "通过某个固定的充分大指标 $N$ 对应的连续函数 $f_N$ 作三项拆分过渡．",
                "hints": ["尝试插入 $-f_N(x) + f_N(x) - f_N(x_0) + f_N(x_0)$．"],
            },
            "formulation": {
                "opening_question": "请尝试完整陈述『连续函数列一致收敛』所能保证的极限函数连续性定理（写明前提与结论）．",
                "target_statement": "设函数列 $\\{f_n\\}$ 在区间 $D$ 上每项都在 $x_0 \\in D$ 处连续，且在 $D$ 上一致收敛于 $f$，则 $f$ 在 $x_0$ 处连续．",
                "boundary_probes": ["若仅在去掉 $x_0$ 的邻域一致收敛结论还成立吗？"],
                "hints": [
                    "需要两个条件：每项 $f_n$ 连续，以及 $f_n$ 在 $D$ 上一致收敛于 $f$．"
                ],
            },
            "proof": {
                "milestones": [
                    {
                        "goal": "利用 $\\varepsilon/3$ 放缩选定公共 $N$ 并结合 $f_N$ 在 $x_0$ 的连续性选定 $\\delta$．",
                        "opening_question": "用三角不等式把 $|f(x) - f(x_0)|$ 拆成三项后，为什么必须先固定 $N$ 再选 $\\delta$？",
                        "hints": [
                            "先由一致收敛对 $\\varepsilon/3$ 取定一个 $N$．",
                            "固定该 $N$ 后，才能利用单个函数 $f_N$ 的连续性取 $\\delta$．",
                        ],
                        "reference_step": "对 $\\varepsilon/3$ 先由一致收敛固定 $N$ 使全区间 $|f_N - f| < \\varepsilon/3$，再对固定的 $f_N$ 取 $\\delta > 0$ 使 $|x - x_0| < \\delta$ 时 $|f_N(x) - f_N(x_0)| < \\varepsilon/3$，三项相加小于 $\\varepsilon$．",
                    }
                ],
                "reference_proof": "对任意 $\\varepsilon > 0$，由一致收敛取 $N$ 使 $\\sup_D |f_N - f| < \\varepsilon/3$；再由 $f_N$ 在 $x_0$ 连续取 $\\delta > 0$，由三角不等式证毕．",
            },
        },
    ],
}


class TeachingRuntime(CallbackRuntime):
    def __init__(self, script):
        super().__init__(script)
        self.steering = None

    def call(self, method, **params):
        if method == IpcMethod.MESSAGE and self.steering is not None:
            return {"accepted": self.steering(params["session_id"], params["message"])}
        return super().call(method, **params)


@contextmanager
def teaching(data, sdk, *, with_learning: bool = True):
    plugins = [
        SettingsPlugin(),
        StubLLMPlugin(),
        AgentPlugin(),
        ReaderPlugin(),
        ConversationPlugin(),
    ]
    if with_learning:
        plugins.append(LearningPlugin())
    plugins.append(TeachingPlugin())
    runtime = build_runtime(
        load_config(data_dir=data),
        llm=sdk,
        plugins=plugins,
    )
    runtime.start()
    try:
        yield runtime
    finally:
        runtime.stop()


def write_note(data: Path, sid: str, text: str, *, with_source: bool = False) -> Path:
    notes_dir = data / "sessions" / sid / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)
    note_path = notes_dir / "note_knowledge.md"
    note_path.write_text(f"# 完整笔记：知识\n\n{text}\n", "utf-8")
    if with_source:
        (data / "sessions" / sid / "lecture_source.md").write_text(
            f"# 课堂原始记录\n\n{text}\n", "utf-8"
        )
    return note_path


def write_plan(conversation_dir: Path, plan_dict: dict = SAMPLE_PLAN) -> None:
    conversation_dir.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(plan_dict, ensure_ascii=False, indent=2)
    (conversation_dir / "plan.json").write_text(raw, "utf-8")
    parsed = parse_discovery_plan(raw)
    (conversation_dir / "plan.md").write_text(render_plan_markdown(parsed), "utf-8")


def start(runtime, sid):
    with navigation_scope(Navigation(class_id=sid)):
        result = runtime.ui.dispatch_action("teaching.start")
    assert result.ok, result.message
    return result.open_page.removeprefix("conversation:")


def send(runtime, conversation_id, text):
    return runtime.ui.dispatch_action(
        "conversation.send", {"conversation_id": conversation_id, "message": text}
    )


def answer(text):
    return {"type": "result", "result": {"final_message": text}}


def ready():
    return {"type": "event", "name": AgentEventType.RUN_READY, "data": {}}


def action_and_wait(runtime, conversation_id, action):
    updates = queue.Queue()
    subscription = runtime.bus.on("ui.changed", updates.put)
    try:
        result = action()
        assert result.ok, result.message
        wait_for_idle(runtime, conversation_id, updates)
    finally:
        subscription.cancel()


def wait_for_idle(runtime, conversation_id, updates):
    service = runtime.services.require("conversation")
    deadline = time.monotonic() + 5
    while service.is_busy(conversation_id):
        updates.get(timeout=max(0, deadline - time.monotonic()))


def test_strict_dependency_gates_reject_raw_transcript_fallback(tmp_path):
    # Only raw transcript exists (no note_knowledge.md): must block plan & teaching!
    raw_dir = tmp_path / "sessions" / "raw-only"
    raw_dir.mkdir(parents=True)
    (raw_dir / "transcript.jsonl").write_text(
        json.dumps({"start": 0, "end": 5, "text": "只有原始语音转写"}) + "\n", "utf-8"
    )
    # Unreviewed draft note must also be rejected!
    draft_dir = tmp_path / "sessions" / "draft-only" / "notes"
    draft_dir.mkdir(parents=True)
    (draft_dir / "note_knowledge.md").write_text(
        "> 生成中，未审阅\n\n# 完整笔记：知识\n\n草稿正文\n", "utf-8"
    )
    # Published note exists, but no plan.json yet: plan generation is allowed, teaching dialogue is blocked!
    write_note(tmp_path, "note-ready", "定理 1：一致收敛保持连续性．")

    with teaching(tmp_path, TeachingRuntime(None)) as runtime:
        for blocked_sid in ("raw-only", "draft-only"):
            with navigation_scope(Navigation(class_id=blocked_sid)):
                plan_res = runtime.ui.dispatch_action("teaching.plan")
            assert not plan_res.ok
            assert "知识笔记" in plan_res.message

        conv_id = start(runtime, "note-ready")
        action_and_wait(
            runtime, conv_id, lambda: send(runtime, conv_id, "可以直接上课吗？")
        )
        conv = runtime.services.require("conversation").get(conv_id)
        assert "尚未生成教案" in conv.messages()[-1]["text"]


def test_teaching_uses_class_identity_and_persists_plan(tmp_path):
    legacy_id = "4bd1f7c9e250"
    legacy = tmp_path / "conversations" / legacy_id
    legacy.mkdir(parents=True)
    (legacy / "meta.json").write_text(
        json.dumps(
            {
                "id": legacy_id,
                "kind": "teaching",
                "context": {"session_id": "lecture"},
            }
        ),
        "utf-8",
    )
    write_note(tmp_path, "lecture", "Lecture knowledge note")
    sdk = TeachingRuntime(lambda _sdk, _params: iter([answer("First reply")]))

    with teaching(tmp_path, sdk) as runtime:
        barrier = threading.Barrier(2)

        def open_lecture():
            barrier.wait(timeout=5)
            return start(runtime, "lecture")

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(open_lecture)
            second = pool.submit(open_lecture)
            assert first.result() == second.result() == "lecture"
        assert start(runtime, "other") == "other"
        assert not runtime.ui.has_page(f"conversation:{legacy_id}")
        service = runtime.services.require("conversation")
        assert [row["id"] for row in service.for_class("lecture")] == ["lecture"]
        for sid in ("boot", "../escape", "path/segment", "path\\segment", "bad\x00id"):
            with navigation_scope(Navigation(class_id=sid)):
                result = runtime.ui.dispatch_action("teaching.start")
            assert not result.ok
            assert not result.open_page

        conversation = service.get("lecture")
        write_plan(conversation.directory)
        action_and_wait(
            runtime, "lecture", lambda: send(runtime, "lecture", "Question")
        )
        assert service.get("lecture").messages()[-1]["text"] == "First reply"

    with teaching(tmp_path, TeachingRuntime(None)) as runtime:
        assert runtime.ui.has_page("conversation:lecture")
        service = runtime.services.require("conversation")
        conversation = service.get("lecture")
        assert [row["text"] for row in conversation.messages()] == [
            "Question",
            "First reply",
        ]
        assert (conversation.directory / "plan.json").is_file()
        assert (conversation.directory / "plan.md").is_file()


def test_plan_logs_draft_preview_and_review_gate(tmp_path):
    write_note(tmp_path, "lecture", "一致收敛与连续性保持定理", with_source=True)
    writer_ready = threading.Event()
    reviewer_ready = threading.Event()
    review = threading.Event()
    publish = threading.Event()
    plan_json_str = json.dumps(SAMPLE_PLAN, ensure_ascii=False)

    def plan_script(sdk, params):
        session = sdk.sessions[params["session_id"]]
        assert "note_knowledge.md" in session["files"]
        assert "lecture_source.md" in session["files"]
        assert session["meta"]["review"]["targets"] == ["plan.json"]
        yield {
            "type": "event",
            "name": AgentEventType.EXECUTION,
            "data": {
                "block": {
                    "id": "tool",
                    "kind": ExecutionBlockKind.TOOL,
                    "status": ExecutionBlockStatus.RUNNING,
                    "name": "read",
                    "arguments": {"path": "note_knowledge.md"},
                },
            },
        }
        writer_ready.set()
        assert review.wait(5)
        yield {
            "type": "event",
            "name": AgentEventType.FILE,
            "data": {"file": "plan.json", "previous": "", "content": plan_json_str},
        }
        yield {
            "type": "event",
            "name": AgentEventType.REVIEWER,
            "data": {"reviewer_id": "review", "finished": False},
        }
        reviewer_ready.set()
        assert publish.wait(5)
        yield {
            "type": "event",
            "name": AgentEventType.REVIEWER,
            "data": {
                "reviewer_id": "review",
                "finished": True,
                "round": 1,
                "content": json.dumps({"correct": True, "findings": []}),
            },
        }
        yield {"type": "result", "result": {"review_passed": True}}

    def plan_controls(state):
        tab = next(tab for tab in state["right_tabs"] if tab["id"] == "teaching")
        panel = BeautifulSoup(tab["toolbox"][0]["blocks"][1]["html"], "html.parser")
        return {button["data-action"]: button for button in panel.select("button")}

    with teaching(tmp_path, TeachingRuntime(plan_script)) as runtime:
        with navigation_scope(Navigation(class_id="lecture")):
            controls = plan_controls(runtime.ui.state())
            assert not controls["teaching.plan"].has_attr("disabled")
            preview = runtime.ui.dispatch_action("teaching.read_plan")
            assert preview.ok
            assert (
                runtime.ui.state()["page_content"][preview.open_page][0]["text"]
                == "没有教案．"
            )
            logs = runtime.ui.dispatch_action("teaching.logs")

        conversation_id = "lecture"
        page = f"conversation:{conversation_id}"
        updates = queue.Queue()
        subscription = runtime.bus.on("ui.changed", updates.put)
        try:
            with navigation_scope(Navigation(class_id=conversation_id)):
                opened = runtime.ui.dispatch_action(
                    "teaching.plan", json.loads(controls["teaching.plan"]["data-value"])
                )
                assert opened.ok and opened.open_page == page
            assert writer_ready.wait(5)
            review.set()
            assert reviewer_ready.wait(5)
            with navigation_scope(
                Navigation(page=preview.open_page, class_id=conversation_id)
            ):
                state = runtime.ui.state()
                title, draft = state["page_content"][preview.open_page]
                assert title["text"] == "教案草稿"
                assert "一致收敛与极限交换" in draft["html"]
            assert not (
                tmp_path / "conversations" / conversation_id / "plan.json"
            ).exists()
            publish.set()
            wait_for_idle(runtime, conversation_id, updates)
            with navigation_scope(
                Navigation(page=preview.open_page, class_id=conversation_id)
            ):
                (published,) = runtime.ui.state()["page_content"][preview.open_page]
                assert "一致收敛与极限交换" in published["text"]
            assert (
                tmp_path / "conversations" / conversation_id / "plan.json"
            ).is_file()
        finally:
            review.set()
            publish.set()
            subscription.cancel()


def test_steering_and_restore_history_in_free_mode(tmp_path):
    write_note(tmp_path, "lecture", "Lecture-specific material")
    started = threading.Event()
    allow_ready = threading.Event()
    queued_delivered = threading.Event()
    interrupted = threading.Event()
    sdk_active = threading.Event()
    received = []

    def steer(session_id, text):
        if not sdk_active.is_set():
            return False
        received.append((session_id, text))
        if text == "Queued before ready":
            queued_delivered.set()
        else:
            interrupted.set()
        return True

    def respond(sdk, params):
        session = sdk.sessions[params["session_id"]]
        tool_names = [t["name"] for t in session["extensions"]["tools"]]
        assert "learning_search" in tool_names
        assert "record_learning" in tool_names
        started.set()
        assert allow_ready.wait(5)
        sdk_active.set()
        yield ready()
        assert interrupted.wait(5)
        yield answer("Answer after interruption")

    sdk = TeachingRuntime(respond)
    sdk.steering = steer
    with teaching(tmp_path, sdk) as runtime:
        conversation_id = start(runtime, "lecture")
        conv = runtime.services.require("conversation").get(conversation_id)
        write_plan(conv.directory)
        updates = queue.Queue()
        runtime.bus.on("ui.changed", updates.put)
        try:
            assert send(runtime, conversation_id, "Initial question").ok
            assert started.wait(5)
            assert send(runtime, conversation_id, "Queued before ready").ok
            allow_ready.set()
            assert queued_delivered.wait(5)
            assert send(runtime, conversation_id, "Change the question").ok
            wait_for_idle(runtime, conversation_id, updates)
        finally:
            allow_ready.set()
            interrupted.set()
        assert [row["text"] for row in conv.messages()] == [
            "Initial question",
            "Queued before ready",
            "Change the question",
            "Answer after interruption",
        ]


def test_socratic_three_stage_discovery_isolation_and_learning_writeback(tmp_path):
    write_note(tmp_path, "lecture", "一致收敛定义与连续函数列一致收敛定理")

    def respond(sdk, params):
        session = sdk.sessions[params["session_id"]]
        role = session["role"]
        instruction = params["instruction"]

        if role == "teaching_assess":
            assert session["files"] == {}
            payload = json.loads(instruction)
            reply = payload["student_reply"]
            if reply == "坏的响应":
                yield answer("not-valid-verdict")
                return
            if reply == "有疑问：什么是上确界？":
                yield answer(json.dumps({"verdict": "question", "gap_or_flaw": ""}))
                return
            if reply == "因为每个点收敛速度随 x 趋近 1 而无限变慢，缺少统一 N":
                yield answer(json.dumps({"verdict": "achieved", "gap_or_flaw": ""}))
                return
            if reply == "漏了量词顺序：对每个 x 存在 N":
                yield answer(
                    json.dumps(
                        {
                            "verdict": "misconception",
                            "gap_or_flaw": "把存在 N 放在了对每个 x 之后，这退化回了逐点收敛．",
                        }
                    )
                )
                return
            if (
                reply
                == "对任意 eps>0 存在公共 N，使 n>N 时对所有 x 都有 |f_n(x)-f(x)|<eps"
            ):
                yield answer(json.dumps({"verdict": "achieved", "gap_or_flaw": ""}))
                return
            if reply == "区间 [0,1) 上 sup x^n = 1 不趋于 0":
                yield answer(json.dumps({"verdict": "achieved", "gap_or_flaw": ""}))
                return
            if reply == "满足 |a+b| <= |a| + |b|":
                yield answer(json.dumps({"verdict": "achieved", "gap_or_flaw": ""}))
                return
            # Unit 2 steps
            yield answer(json.dumps({"verdict": "achieved", "gap_or_flaw": ""}))
            return

        # Socratic tutor role: verify strict spoiler isolation!
        assert role == "teaching"
        assert "plan.json" not in session["files"]
        assert "plan.md" not in session["files"]
        assert "note_knowledge.md" not in session["files"]
        assert SAMPLE_PLAN["units"][0]["proof"]["reference_proof"] not in instruction

        if "诊断小题" in instruction:
            yield answer(
                json.dumps(
                    {
                        "topic": "Triangle inequality (三角不等式)",
                        "question": "绝对值三角不等式怎样把 $|a - c|$ 用中间量 $b$ 拆开？",
                    },
                    ensure_ascii=False,
                )
            )
        elif "学生正在回答前置知识诊断题" in instruction:
            yield answer(
                "很好，$|a - c| \\le |a - b| + |b - c|$ 正是后续三项拆分的基础．"
            )
        elif "什么是上确界" in instruction:
            yield answer(
                "上确界是集合的最小上界．试想在 $[0, 1)$ 上 $x^n$ 能无限接近哪个值？"
            )
        else:
            # Misconception Socratic counterexample probe
            assert "退化回了逐点收敛" in instruction
            assert (
                SAMPLE_PLAN["units"][0]["formulation"]["target_statement"]
                not in instruction
            )
            yield answer(
                "如果对每个 $x$ 各自选 $N$，刚才的 $f_n(x)=x^n$ 是否也满足你的说法？怎样调整量词顺序才能用一个 $N$ 管住所有 $x$？"
            )

    def press(runtime, conversation, action, turn=None):
        if turn is None:
            turn = max(
                (
                    i
                    for i, row in enumerate(conversation.messages())
                    if row["role"] == "assistant"
                ),
                default=-1,
            )
        action_and_wait(
            runtime,
            conversation.id,
            lambda: runtime.ui.dispatch_action(
                f"teaching.{action}",
                {"conversation_id": conversation.id, "turn": turn},
            ),
        )

    def submit(runtime, conversation, text):
        action_and_wait(
            runtime, conversation.id, lambda: send(runtime, conversation.id, text)
        )

    with teaching(tmp_path, TeachingRuntime(respond)) as runtime:
        conv_id = start(runtime, "lecture")
        conv = runtime.services.require("conversation").get(conv_id)
        write_plan(conv.directory)
        learning_svc = runtime.services.require("learning")

        # Start Unit 1 Stage 1 (Motivation): target_statement MUST NOT be revealed!
        press(runtime, conv, "practice")
        msg = conv.messages()[-1]["text"]
        assert "动机探索" in msg
        assert SAMPLE_PLAN["units"][0]["motivation"]["scenario"] in msg
        assert SAMPLE_PLAN["units"][0]["formulation"]["target_statement"] not in msg

        # Achieve Motivation -> transitions to Stage 2 (Formulation), still hiding target_statement!
        submit(runtime, conv, "因为每个点收敛速度随 x 趋近 1 而无限变慢，缺少统一 N")
        msg = conv.messages()[-1]["text"]
        assert "命题猜想与表述" in msg
        assert SAMPLE_PLAN["units"][0]["formulation"]["target_statement"] not in msg

        # Misconception in Formulation -> Socratic counterexample without spoiling target_statement!
        submit(runtime, conv, "漏了量词顺序：对每个 x 存在 N")
        msg = conv.messages()[-1]["text"]
        assert "量词顺序" in msg
        assert SAMPLE_PLAN["units"][0]["formulation"]["target_statement"] not in msg

        # Invalid grader output handled gracefully
        submit(runtime, conv, "坏的响应")
        assert "未能评阅" in conv.messages()[-1]["text"]

        # Achieve Formulation -> transitions to Stage 3 (Proof) and confirms target_statement!
        submit(
            runtime,
            conv,
            "对任意 eps>0 存在公共 N，使 n>N 时对所有 x 都有 |f_n(x)-f(x)|<eps",
        )
        msg = conv.messages()[-1]["text"]
        assert "自主推导与证明" in msg
        assert SAMPLE_PLAN["units"][0]["formulation"]["target_statement"] in msg

        # Mid-stage student question -> answered without spoiling proof
        submit(runtime, conv, "有疑问：什么是上确界？")
        assert "最小上界" in conv.messages()[-1]["text"]

        # Achieve Unit 1 Proof with ZERO hints -> writes PROFICIENT to LearningStore
        # and transitions to Unit 2 Motivation!
        submit(runtime, conv, "区间 [0,1) 上 sup x^n = 1 不趋于 0")
        msg = conv.messages()[-1]["text"]
        assert "单元 2/2 · 动机探索" in msg
        u1_records = learning_svc.search("一致收敛", keywords=["Uniform convergence"])
        assert len(u1_records) == 1
        assert u1_records[0]["level"] == "proficient"

        # Prerequisite check during Unit 2 -> grades & writes prerequisite to LearningStore!
        press(runtime, conv, "prerequisite")
        assert "三角不等式" in conv.messages()[-1]["text"]
        submit(runtime, conv, "满足 |a+b| <= |a| + |b|")
        prereq_records = learning_svc.search("三角不等式", keywords=["Triangle"])
        assert len(prereq_records) == 1
        assert prereq_records[0]["level"] == "understand"

        # Pause and persist across restart
        press(runtime, conv, "pause")
        assert "已暂停" in conv.messages()[-1]["text"]

    # Resume after restart, use 1 hint in Unit 2 -> writes UNDERSTAND to LearningStore!
    with teaching(tmp_path, TeachingRuntime(respond)) as runtime:
        conv = runtime.services.require("conversation").get("lecture")
        learning_svc = runtime.services.require("learning")
        press(runtime, conv, "practice")
        assert "单元 2/2 · 动机探索" in conv.messages()[-1]["text"]

        press(runtime, conv, "hint")
        assert (
            SAMPLE_PLAN["units"][1]["motivation"]["hints"][0]
            in conv.messages()[-1]["text"]
        )

        submit(runtime, conv, "插入 f_N 过渡")
        submit(runtime, conv, "每项连续且一致收敛则极限连续")
        submit(runtime, conv, "先定 N 再定 delta")
        assert "自主探索已完成" in conv.messages()[-1]["text"]

        u2_records = learning_svc.search("连续性", keywords=["Uniform limit"])
        assert len(u2_records) == 1
        assert u2_records[0]["level"] == "understand"

        # Restart discovery and test Explain (reveal) -> writes IMPRESSION!
        press(runtime, conv, "practice")
        press(runtime, conv, "skip")
        assert "单元 2/2" in conv.messages()[-1]["text"]
        press(runtime, conv, "explain")  # reveals motivation
        press(runtime, conv, "explain")  # reveals formulation
        press(
            runtime, conv, "explain"
        )  # reveals proof -> finishes unit with revealed=True
        u2_after_reveal = learning_svc.search("连续性", keywords=["Uniform limit"])
        assert u2_after_reveal[0]["level"] == "impression"
