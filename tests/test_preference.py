import json

import pytest
from test_agent import CallbackRuntime, StubLLMPlugin

from config import load_config
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.preference import PreferencePlugin
from plugins.preference.store import Operation, Preference, PreferenceStore, Scope


@pytest.fixture
def services(tmp_path):
    def start():
        sdk = CallbackRuntime()
        runtime = build_runtime(
            load_config(data_dir=tmp_path),
            llm=sdk,
            plugins=[StubLLMPlugin(), AgentPlugin(), PreferencePlugin()],
        )
        runtime.start()
        return runtime, runtime.services.require("agent"), sdk

    return start


def request(sdk, session, kind, name, arguments):
    return sdk.callback_handler(
        {
            "session_id": session.id,
            "role": session.role,
            "kind": kind,
            "name": name,
            "arguments": arguments,
        }
    )


def context(sdk, session):
    text = request(sdk, session, "context", "context", {})
    return json.loads(text.splitlines()[-1]) if text else []


def propose(sdk, session, **values):
    return request(
        sdk,
        session,
        "tool",
        "propose_preference",
        {"parameters": values, "workspace": {}},
    )


def test_scope_changes_are_visible_in_live_agent_sessions(services):
    runtime, agent, sdk = services()
    try:
        service = runtime.services.require("preference")
        ask = agent.create_session("Ask", role="ask_instant")
        note = agent.create_session("Write", role="note_writer")
        service.create(text="Give the result first", scope="ask")
        (item,) = context(sdk, ask)
        assert context(sdk, note) == []
        service.delete(item["id"])
        assert context(sdk, ask) == []
        service.create(text="Explain why", scope="notes")
        assert context(sdk, note)[0]["text"] == "Explain why"
        assert sdk.sessions[note.id]["extensions"]["tools"] == []
    finally:
        runtime.stop()


def test_suggestions_require_acceptance_and_survive_restart(services):
    runtime, agent, sdk = services()
    try:
        ask = agent.create_session("Ask", role="ask_research")
        result = propose(sdk, ask, op="add", text="Explain conditions", scopes=["ask"])
        suggestion = result["details"]["id"]
        assert context(sdk, ask) == []
    finally:
        runtime.stop()
    runtime, agent, sdk = services()
    try:
        service = runtime.services.require("preference")
        assert service.list_all()["pending"][0]["id"] == suggestion
        service.resolve(suggestion, True)
        ask = agent.create_session("Ask", role="ask_research")
        assert context(sdk, ask)[0]["text"] == "Explain conditions"
        with pytest.raises(ValueError):
            service.resolve(suggestion, True)
    finally:
        runtime.stop()


def test_stale_suggestion_cannot_overwrite_manual_edit(tmp_path):
    store = PreferenceStore(tmp_path / "preferences.sqlite3")
    store.save(Preference("Original", frozenset({Scope.ASK})))
    key, _ = store.items()[0]
    suggestion = store.propose(
        Operation.UPDATE,
        Preference("Proposed", frozenset({Scope.ASK})),
        target=key,
        visible_scope=Scope.ASK,
    )
    store.save(Preference("Manual edit", frozenset({Scope.ASK})), key)
    with pytest.raises(ValueError):
        store.resolve(suggestion, accept=True)
    assert store.items()[0][1].text == "Manual edit"
    store.resolve(suggestion, accept=False)
    assert store.suggestions() == []
