from __future__ import annotations

import json
from contextlib import contextmanager

import numpy as np
import pytest

from config import load_config
from core.navigation import Navigation, navigation_scope
from core.runtime import build_runtime
from plugins.agent import AgentPlugin
from plugins.learning.embeddings import (
    BASE_URL,
    MODEL,
    SAVE_ACTION,
    EmbeddingBatch,
    EmbeddingError,
)
from plugins.learning.plugin import PAGE_ID, LearningPlugin
from plugins.settings import SettingsPlugin
from test_agent import CallbackRuntime, StubLLMPlugin


@contextmanager
def learning(tmp_path):
    sdk = CallbackRuntime()
    sdk.register_role("fixture", "teaching", "Teaching")
    sdk.register_role("fixture", "teaching_plan", "Teaching plan")
    sdk.register_role("fixture", "note_writer", "Note writer")
    sdk.register_role("fixture", "note_review", "Note review")
    plugin = LearningPlugin()
    runtime = build_runtime(
        load_config(data_dir=tmp_path),
        llm=sdk,
        plugins=[SettingsPlugin(), StubLLMPlugin(), AgentPlugin(), plugin],
    )
    runtime.start()
    try:
        yield runtime, sdk, plugin
    finally:
        runtime.stop()


def invoke(sdk, session, name, **parameters):
    return sdk.callback_handler(
        {
            "kind": "tool",
            "name": name,
            "session_id": session.id,
            "role": session.role,
            "arguments": {"parameters": parameters, "workspace": {}},
        }
    )


def assessment(topic, *, level="unfamiliar", evidence="I do not know this method."):
    return {"topic": topic, "level": level, "evidence": evidence}


def configure(runtime, *, endpoint="http://test.local/v1", model="model"):
    result = runtime.ui.dispatch_action(SAVE_ACTION, {BASE_URL: endpoint, MODEL: model})
    assert result.ok, result.message


def search(sdk, session, query, **options):
    result = invoke(sdk, session, "learning_search", query=query, **options)
    assert not result.get("isError"), result["content"]
    return json.loads(result["content"][0]["text"])


def learning_settings(runtime):
    page = "settings:main"
    with navigation_scope(Navigation(page=page, pages=[page])):
        (settings,) = runtime.ui.state()["page_content"][page]
    (section,) = (tab for tab in settings["tabs"] if tab["title"] == "学情")
    return section["blocks"]


def learning_page(runtime):
    with navigation_scope(Navigation(page=PAGE_ID, pages=[PAGE_ID])):
        return runtime.ui.state()["page_content"][PAGE_ID]


def test_direct_record_saves_rewritten_evidence_and_merges_topics(tmp_path):
    quote = "Me no know binary search."
    evidence = "The student does not know how binary search works."
    with learning(tmp_path) as (runtime, sdk, plugin):
        agent = runtime.services.require("agent")
        ask = agent.create_session(
            "Ask", role="ask_research", student_source=lambda: [quote]
        )
        no_source = agent.create_session("No source", role="ask_instant")
        values = assessment("Binary search", evidence=evidence)
        assert invoke(sdk, no_source, "record_learning", **values)["isError"]
        copied = {**values, "evidence": quote}
        assert invoke(sdk, ask, "record_learning", **copied)["isError"]
        assert invoke(sdk, ask, "record_learning", source_message=2, **values)[
            "isError"
        ]
        for invalid_level in ("unknown", "preferred"):
            invalid = {**values, "level": invalid_level}
            assert invoke(sdk, ask, "record_learning", **invalid)["isError"]
            assert not runtime.ui.dispatch_action("learning.save", invalid).ok

        created = invoke(sdk, ask, "record_learning", **values)
        assert not created.get("isError"), created
        assert created["details"]["created"] is True
        first_id = created["details"]["record_id"]

        # Immediate recall via LLM-written keywords without any embedding endpoint
        found = search(sdk, ask, "二分查找与折半搜索", keywords=["binary", "二分"])
        assert len(found) == 1
        assert found[0]["id"] == first_id
        assert found[0]["topic"] == "Binary search"
        assert found[0]["level"] == "unfamiliar"

        # Case-insensitive normalized topic merge when id is omitted
        merged = invoke(
            sdk,
            ask,
            "record_learning",
            topic="  binary   search ",
            level="proficient",
            evidence="The student can implement binary search independently.",
        )
        assert not merged.get("isError")
        assert merged["details"]["created"] is False
        assert merged["details"]["record_id"] == first_id
        (record,) = plugin.store.records()
        assert record.id == first_id
        assert record.assessment.level == "proficient"

    # Persisted across restart and editable on dedicated learning:main page
    with learning(tmp_path) as (runtime, sdk, plugin):
        opened = runtime.ui.dispatch_action("learning.open_page")
        assert opened.ok and opened.open_page == PAGE_ID
        blocks = learning_page(runtime)
        cards = next(block for block in blocks if block.get("id") == "learning.records")
        assert len(cards["items"]) == 1
        assert "能独立运用" in cards["items"][0]["title"]
        assert not any(
            block.get("id") == "learning.suggestions"
            for block in learning_settings(runtime)
        )

        # Inline edit via UI action
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                "id": str(first_id),
                "topic": "Binary search (二分查找)",
                "level": "understand",
                "evidence": "The student follows the invariant proof step by step.",
            },
        ).ok
        (edited,) = plugin.store.records()
        assert edited.assessment.topic == "Binary search (二分查找)"
        assert edited.assessment.level == "understand"

        # Service facade direct write & search
        svc = runtime.services.require("learning")
        svc_saved = svc.record(
            "Cauchy-Schwarz inequality (柯西不等式)",
            "proficient",
            "The student proved the inner-product inequality independently.",
        )
        assert svc_saved["created"] is True
        hits = svc.search("柯西不等式", keywords=["Cauchy", "柯西"])
        assert hits[0]["topic"] == "Cauchy-Schwarz inequality (柯西不等式)"

        assert runtime.ui.dispatch_action("learning.remove", {"id": first_id}).ok
        assert len(plugin.store.records()) == 1


def test_role_permissions_and_note_extensions(tmp_path):
    with learning(tmp_path) as (runtime, sdk, _plugin):
        agent = runtime.services.require("agent")
        plan = agent.create_session("Plan", role="teaching_plan")
        writer = agent.create_session("Writer", role="note_writer")
        reviewer = agent.create_session("Reviewer", role="note_review")
        teaching = agent.create_session(
            "Teaching",
            role="teaching",
            student_source=lambda: ("I already mastered integration by parts.",),
        )

        for session in (plan, writer, reviewer):
            with pytest.raises(KeyError, match="not declared"):
                invoke(
                    sdk,
                    session,
                    "record_learning",
                    **assessment("Integration by parts"),
                )
            assert search(sdk, session, "integration", keywords=["integration"]) == []

        saved = invoke(
            sdk,
            teaching,
            "record_learning",
            topic="Integration by parts (分部积分)",
            level="proficient",
            evidence="The student can apply integration by parts fluently.",
        )
        assert not saved.get("isError")

        writer_hits = search(
            sdk, writer, "求不定积分的方法", keywords=["分部积分", "parts"]
        )
        reviewer_hits = search(
            sdk, reviewer, "integration techniques", keywords=["integration by parts"]
        )
        assert writer_hits[0]["level"] == "proficient"
        assert reviewer_hits[0]["id"] == writer_hits[0]["id"]

        writer_prompts = sdk.sessions[writer.id]["extensions"]["prompts"]
        reviewer_prompts = sdk.sessions[reviewer.id]["extensions"]["prompts"]
        assert any("proficient" in p and "略去" in p for p in writer_prompts)
        assert any("proficient" in p and "豁免" in p for p in reviewer_prompts)


def test_substring_fuzzy_search_without_embedding_or_tokenizer(tmp_path):
    with learning(tmp_path) as (runtime, sdk, _plugin):
        svc = runtime.services.require("learning")
        svc.record(
            " Dominated convergence theorem (控制收敛定理) ",
            "unfamiliar",
            "The student has not studied Lebesgue integral limit interchange.",
        )
        svc.record(
            "Uniform convergence (一致收敛)",
            "proficient",
            "The student independently constructs supremum norm bounds.",
        )
        writer = runtime.services.require("agent").create_session(
            "Writer", role="note_writer"
        )
        # Pure substring matches without word segmentation
        res = search(
            sdk,
            writer,
            "极限与积分交换顺序",
            keywords=["控制收敛", "Lebesgue", "dominated"],
        )
        assert len(res) == 1
        assert "控制收敛定理" in res[0]["topic"]

        # Unmatched substring returns empty list cleanly without EmbeddingError
        assert (
            search(sdk, writer, "拉格朗日乘数法", keywords=["Lagrange", "乘数"]) == []
        )

        # UI search works without embedding configuration
        ui_res = runtime.ui.dispatch_action(
            "learning.search", {"query": "一致收敛", "keywords": "supremum"}
        )
        assert ui_res.ok
        assert "一致收敛" in ui_res.data["blocks"][0]["text"]


def test_hybrid_search_combines_vectors_and_keywords_and_reuses_index(
    tmp_path, monkeypatch
):
    calls = []
    texts = {
        "semantic query": [1.0, 0.0],
        "二分查找": [1.0, 0.0],
        "分部积分": [0.0, 1.0],
        "条件概率": [0.0, 1.0],
    }

    def embed(_config, inputs):
        calls.append(inputs)
        return EmbeddingBatch(
            "response-model",
            np.asarray([texts[text] for text in inputs], dtype=np.float32),
        )

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        configure(runtime)
        agent = runtime.services.require("agent")
        ask = agent.create_session(
            "Ask", role="ask_instant", student_source=lambda: ["I do not know it."]
        )
        id1 = plugin.store.create(
            plugin.store._assessment_cls("分部积分")
            if hasattr(plugin.store, "_assessment_cls")
            else __import__(
                "plugins.learning.store", fromlist=["Assessment"]
            ).Assessment(
                "分部积分",
                __import__(
                    "plugins.learning.store", fromlist=["Level"]
                ).Level.UNFAMILIAR,
                "I do not know this method.",
            )
        )
        from plugins.learning.store import Assessment, Level

        id2 = plugin.store.create(
            Assessment("二分查找", Level.UNFAMILIAR, "I do not know this method.")
        )
        id3 = plugin.store.create(
            Assessment("二分查找", Level.UNFAMILIAR, "I do not know this method.")
        )
        assert id1 < id2 < id3
        learning_settings(runtime)
        assert calls == []
        assert invoke(sdk, ask, "learning_search", query="semantic query", limit=0)[
            "isError"
        ]
        result = search(sdk, ask, "semantic query", limit=2)
        first, second = result
        assert first["topic"] == second["topic"] == "二分查找"
        assert first["id"] < second["id"]
        assert calls == [["semantic query"], ["分部积分", "二分查找", "二分查找"]]

        # Hybrid boost: passing keyword "分部" boosts "分部积分" even when dense favors "二分查找"
        calls.clear()
        hybrid = search(sdk, ask, "semantic query", keywords=["分部"], limit=2)
        assert hybrid[0]["topic"] == "分部积分"

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        agent = runtime.services.require("agent")
        plan = agent.create_session("Plan", role="teaching_plan")
        calls.clear()
        assert search(sdk, plan, "semantic query", limit=2) == result
        assert calls == [["semantic query"]]
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment(
                    "二分查找",
                    level="proficient",
                    evidence="I can apply it without help.",
                ),
                "id": str(first["id"]),
            },
        ).ok
        calls.clear()
        (updated,) = search(sdk, plan, "semantic query", limit=1)
        assert updated["level"] == "proficient"
        assert updated["evidence"] == "I can apply it without help."
        assert calls == [["semantic query"]]
        assert runtime.ui.dispatch_action("learning.remove", {"id": second["id"]}).ok
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment("条件概率"),
                "id": str(first["id"]),
            },
        ).ok
        calls.clear()
        rows = search(sdk, plan, "semantic query")
        assert [row["topic"] for row in rows] == ["分部积分", "条件概率"]
        assert calls == [["semantic query"], ["条件概率"]]
        calls.clear()
        assert runtime.ui.dispatch_action("learning.rebuild_index").ok
        assert calls == []
        viewed = runtime.ui.dispatch_action(
            "learning.search", {"query": "semantic query"}
        )
        assert viewed.ok and not viewed.refresh
        assert "条件概率" in viewed.data["blocks"][1]["text"]
        assert calls == [["semantic query"], ["分部积分", "条件概率"]]
        cleared = runtime.ui.dispatch_action("learning.search", {"query": " "})
        assert cleared.data == {"blocks": None}
        assert not cleared.refresh


def test_search_reindexes_when_vector_space_changes(tmp_path, monkeypatch):
    calls = []
    response_model = "served-model"
    dimensions = 2

    def embed(config, texts):
        calls.append((config.base_url, config.model, texts))
        vector = [1.0] + [0.0] * (dimensions - 1)
        return EmbeddingBatch(
            response_model, np.asarray([vector] * len(texts), dtype=np.float32)
        )

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        plan = runtime.services.require("agent").create_session(
            "Plan", role="teaching_plan"
        )
        assert runtime.ui.dispatch_action("learning.save", assessment("A topic")).ok
        options = [
            ("http://first.local/v1", "model-1", "served-model", 2),
            ("http://second.local/v1", "model-1", "served-model", 2),
            ("http://second.local/v1", "model-2", "served-model", 2),
            ("http://second.local/v1", "model-2", "alias", 2),
            ("http://second.local/v1", "model-2", "alias", 3),
        ]
        for endpoint, model, response_model, dimensions in options:
            configure(runtime, endpoint=endpoint, model=model)
            calls.clear()
            (row,) = search(sdk, plan, "query")
            assert row["topic"] == "A topic"
            assert calls == [
                (endpoint, model, ["query"]),
                (endpoint, model, ["A topic"]),
            ]


def test_broken_configured_embedding_falls_back_when_keywords_given_and_never_blocks_edit(
    tmp_path, monkeypatch
):
    def broken(_config, _texts):
        raise EmbeddingError("向量端点无法访问．")

    with learning(tmp_path) as (runtime, sdk, plugin):
        monkeypatch.setattr(plugin._encoder, "embed", broken)
        agent = runtime.services.require("agent")
        quote = "I can follow the derivation."
        ask = agent.create_session(
            "Ask", role="ask_instant", student_source=lambda: [quote]
        )
        saved = invoke(
            sdk,
            ask,
            "record_learning",
            **assessment(
                "Fourier series",
                level="understand",
                evidence="The student can follow the Fourier series derivation.",
            ),
        )
        assert not saved.get("isError")
        # Without configured endpoint, pure substring search works seamlessly
        assert len(search(sdk, ask, "Fourier", keywords=["Fourier"])) == 1

        # With broken configured endpoint: pure query without keywords surfaces error,
        # while LLM call with keywords gracefully falls back to substring fuzzy match
        configure(runtime)
        failed = runtime.ui.dispatch_action("learning.search", {"query": "query"})
        assert not failed.ok and failed.message == "向量端点无法访问．"
        assert invoke(sdk, ask, "learning_search", query="query")["isError"]
        fallback = search(sdk, ask, "Fourier", keywords=["Fourier"])
        assert len(fallback) == 1 and fallback[0]["topic"] == "Fourier series"

        (record,) = plugin.store.records()
        assert runtime.ui.dispatch_action(
            "learning.save",
            {
                **assessment("Fourier transform"),
                "id": str(record.id),
            },
        ).ok
        (updated,) = plugin.store.records()
        assert updated.assessment.topic == "Fourier transform"


@pytest.mark.parametrize(("response_model", "dimensions"), [("other", 2), ("model", 3)])
def test_search_rejects_inconsistent_vector_spaces(
    tmp_path, monkeypatch, response_model, dimensions
):
    def embed(_config, texts):
        if texts == ["query"]:
            return EmbeddingBatch("model", np.asarray([[1.0, 0.0]], dtype=np.float32))
        return EmbeddingBatch(
            response_model,
            np.asarray([[1.0] + [0.0] * (dimensions - 1)], dtype=np.float32),
        )

    with learning(tmp_path) as (runtime, _sdk, plugin):
        configure(runtime)
        monkeypatch.setattr(plugin._encoder, "embed", embed)
        assert runtime.ui.dispatch_action("learning.save", assessment("A topic")).ok
        failed = runtime.ui.dispatch_action("learning.search", {"query": "query"})
        assert not failed.ok and "模型或维数不一致" in failed.message
