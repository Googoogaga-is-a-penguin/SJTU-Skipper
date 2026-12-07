import logging
import threading
from types import SimpleNamespace

import pytest

from core.ui import UIManager
from integrations.sjtu_canvas import InputError
from plugins.notes.types import NotePhase
from plugins.notes.view import NotesView


@pytest.mark.parametrize("mode", ["direct", "skip"])
def test_stop_policy_is_session_bound(mode):
    calls = []
    plugin = NotesView()
    plugin.pipeline = SimpleNamespace(finalize=calls.append)
    plugin.settings = SimpleNamespace(get=lambda key, default: mode)
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            current=SimpleNamespace(session_id="current-course"),
            get_session=lambda sid: SimpleNamespace(meta={}),
        )
    )
    plugin._stopped({"session_id": "ended-course"})
    assert calls == (["ended-course"] if mode == "direct" else [])


def test_stale_stop_ignored():
    calls = []
    plugin = NotesView()
    plugin.pipeline = SimpleNamespace(finalize=calls.append)
    plugin.settings = SimpleNamespace(get=lambda key, default: "direct")
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            get_session=lambda sid: SimpleNamespace(started_at=2, meta={})
        )
    )
    plugin._stopped({"session_id": "course", "started_at": 1, "meta": {}})
    assert calls == []


def test_log_pages_keep_their_session(navigation):
    from tests.support import FakeSettings

    ui = UIManager()
    streams = SimpleNamespace(
        get_session=lambda sid: SimpleNamespace(
            meta={"course_name": "概率论", "class_label": sid}
        )
    )
    navigation.class_id = "first"
    states = {
        sid: {
            "session_id": sid,
            "generation_state": "finished",
            "phase": NotePhase.PUBLISHED,
            "has_publication": True,
            "published_end": 12,
            "tasks": [{"agents": {"main": {"role": "main", "label": sid}}}],
            "error": "generation failed" if sid == "first" else "",
            "errors": [{"error": "source failed"}, {"error": "source failed"}]
            if sid == "first"
            else [],
        }
        for sid in ("first", "second")
    }
    services = {
        "settings": FakeSettings(),
        "notes": SimpleNamespace(status=states.__getitem__),
    }
    plugin = NotesView()
    plugin.setup(
        SimpleNamespace(
            streams=streams,
            ui=ui,
            require=services.__getitem__,
            register_service=lambda *args: None,
            events=SimpleNamespace(on=lambda *args, **kwargs: None),
        ),
        services["notes"],
    )
    try:
        result = ui.dispatch_action("notes.logs", {})
        first_page = result.open_page
        ui.open_page(first_page)
        navigation.class_id = "second"
        second_page = ui.dispatch_action("notes.logs", {}).open_page
        ui.open_page(second_page)
        assert second_page != first_page
        states["first"]["tasks"][0]["agents"]["main"]["label"] = "updated first"
        ui.open_page(first_page)
        first = ui.state()["page_content"][first_page]
        assert first[0]["agents"][0]["label"] == "updated first"
        assert all(block["type"] == "agent_activity" for block in first)
        ui.open_page(second_page)
        assert (
            ui.state()["page_content"][second_page][0]["agents"][0]["label"] == "second"
        )
        titles = {page["id"]: page["title"] for page in ui.state()["pages"]}
        assert titles[first_page] == "Agent 日志 · 概率论 first"
        assert titles[second_page] == "Agent 日志 · 概率论 second"
        assert ui.dispatch_action("notes.logs", {}).open_page == second_page
    finally:
        plugin.teardown()
    assert not ui.has_page(first_page) and not ui.has_page(second_page)


@pytest.mark.parametrize("selected", ["", "boot"])
def test_empty_selection_hides_notes(selected, navigation):
    plugin = NotesView()
    navigation.class_id = selected
    plugin.ctx = SimpleNamespace(
        streams=SimpleNamespace(
            current=SimpleNamespace(session_id="processing"),
        )
    )
    assert plugin._render() == []
    for action in (
        "_generate",
        "_update",
        "_stop",
        "_delete",
        "_read",
        "_logs",
        "_fill_again",
    ):
        assert not getattr(plugin, action)({})["ok"]


@pytest.mark.parametrize("target", ["", "boot", "../unknown"])
def test_invalid_action_target_rejected(target, navigation):
    plugin = NotesView()
    navigation.class_id = "selected"
    plugin.ctx = SimpleNamespace()
    for action in (
        "_generate",
        "_update",
        "_stop",
        "_delete",
        "_read",
        "_logs",
        "_fill_again",
    ):
        assert not getattr(plugin, action)({"session_id": target})["ok"]


@pytest.mark.parametrize(
    ("outcome", "notice"),
    [
        (False, "未取得录播．"),
        (InputError("输入源正在使用，未开始补录．"), "输入源正在使用，未开始补录．"),
        (OSError("Unavailable"), "录播查询失败．"),
        (True, ""),
    ],
)
def test_fill_checks_once(outcome, notice, navigation):
    plugin = NotesView()
    navigation.class_id = "lecture"
    checked = []
    finalized = []
    plugin.pipeline = SimpleNamespace(
        finalize=lambda sid: finalized.append(sid) or True,
    )
    plugin.ctx = SimpleNamespace(logger=logging.getLogger(__name__))

    def look_up(sid):
        checked.append(sid)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    plugin.gap_filler = look_up
    plugin.notices[navigation.class_id] = "正在查询录播．"
    plugin._query_recording(navigation.class_id)
    assert checked == ["lecture"]
    assert finalized == (["lecture"] if notice else [])
    assert plugin.notices.get("lecture", "") == (
        f"{notice}笔记将使用已有来源．" if notice else ""
    )


def test_fill_does_not_start_twice(navigation):
    plugin = NotesView()
    navigation.class_id = "lecture"
    arrived, release = threading.Event(), threading.Event()
    plugin.ctx = SimpleNamespace(ui=UIManager())

    def look_up(sid):
        assert sid == "lecture"
        arrived.set()
        return release.wait(3)

    plugin.gap_filler = look_up
    assert plugin._fill_again({})["ok"]
    with plugin.fill_lock:
        thread = plugin.fill_threads["lecture"]
    try:
        assert arrived.wait(3)
        assert not plugin._fill_again({})["ok"]
    finally:
        release.set()
        thread.join(3)
    assert "lecture" not in plugin.notices
