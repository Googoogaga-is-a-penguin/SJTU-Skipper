import json
from types import SimpleNamespace

import numpy as np
import pytest

from plugins.learning.embeddings import EmbeddingBatch, EmbeddingError
from plugins.learning.plugin import LearningPlugin
from tests.support import FakeSettings, plugin_context


@pytest.fixture
def learning(tmp_path):
    settings = FakeSettings()
    plugin = LearningPlugin()
    extensions = []
    agent = SimpleNamespace(
        list_roles=lambda: [
            {"id": role}
            for role in ("ask_instant", "ask_research", "note_writer", "note_review")
        ],
        register_extension=lambda owner, extension: extensions.append(extension),
        extensions=extensions,
    )
    ctx = plugin_context(
        tmp_path, "learning", services={"settings": settings, "agent": agent}
    )
    plugin.setup(ctx)
    try:
        yield ctx.require("learning"), plugin, settings
    finally:
        plugin.teardown()


def test_learning_merge_edit_delete_and_reload(learning, tmp_path):
    service, plugin, _ = learning
    first = service.upsert("Binary Search", "unfamiliar", "Cannot derive the bounds")
    again = service.upsert("binary search", "understand", "Can explain the invariant")
    assert first["id"] == again["id"]
    assert again["created"] is False
    assert len(service.records()) == 1
    service.upsert(
        "Binary Search", "proficient", "Solved independently", record_id=first["id"]
    )
    assert service.search("independently")[0]["level"] == "proficient"
    plugin.store.close()
    assert service.records()[0].assessment.evidence == "Solved independently"
    service.delete(first["id"])
    assert service.records() == []


@pytest.mark.parametrize(
    "topic,level,evidence",
    [
        ("", "understand", "Evidence"),
        ("Topic", "invalid", "Evidence"),
        ("Topic", "understand", ""),
    ],
)
def test_invalid_assessment_does_not_modify_store(learning, topic, level, evidence):
    service, _, _ = learning
    with pytest.raises(ValueError):
        service.upsert(topic, level, evidence)
    assert service.records() == []


def test_keyword_search_is_case_insensitive_and_limited(learning):
    service, _, _ = learning
    service.upsert("Binary Search", "understand", "Loop invariant")
    service.upsert("Integration", "unfamiliar", "Integration by parts")
    service.upsert("Probability", "understand", "Conditional probability")
    assert [item["topic"] for item in service.search("BINARY")] == ["Binary Search"]
    assert [
        item["topic"] for item in service.search("missing", keywords=["invariant"])
    ] == ["Binary Search"]
    assert service.search("missing") == []
    assert (
        len(service.search("", keywords=["integration", "probability"], limit=1)) == 1
    )


def test_vector_index_reuse_and_invalidation(learning, monkeypatch):
    service, plugin, settings = learning
    settings.set_many(
        {
            "learning.embedding_base_url": "https://encoder.test/v1",
            "learning.embedding_model": "encoder",
        }
    )
    service.upsert("Alpha", "understand", "A")
    service.upsert("Beta", "unfamiliar", "B")
    calls = []

    def embed(config, texts):
        calls.append(list(texts))
        vectors = [[0, 1] if text == "Beta" else [1, 0] for text in texts]
        return EmbeddingBatch("served", np.asarray(vectors, dtype=np.float32))

    monkeypatch.setattr(plugin._encoder, "embed", embed)
    assert service.search("query")[0]["topic"] == "Alpha"
    service.search("query")
    assert calls == [["query"], ["Alpha", "Beta"], ["query"]]
    service.rebuild()
    service.search("query")
    assert calls[-1] == ["Alpha", "Beta"]
    settings.set("learning.embedding_model", "other")
    service.search("query")
    assert calls[-1] == ["Alpha", "Beta"]


def test_embedding_failure_uses_explicit_keywords_only(learning, monkeypatch):
    service, plugin, settings = learning
    service.upsert("Alpha", "understand", "Evidence")
    settings.set_many(
        {
            "learning.embedding_base_url": "https://encoder.test/v1",
            "learning.embedding_model": "encoder",
        }
    )

    def fail(*args):
        raise EmbeddingError("Encoder unavailable")

    monkeypatch.setattr(plugin._encoder, "embed", fail)
    with pytest.raises(EmbeddingError):
        service.search("Alpha")
    assert service.search("query", keywords=["Alpha"])[0]["topic"] == "Alpha"


def test_exact_topic_outranks_evidence_match(learning):
    service, _, _ = learning
    service.upsert("Another topic", "understand", "Uses binary search")
    service.upsert("Binary Search", "understand", "Knows invariant")
    assert service.search("binary search", limit=1)[0]["topic"] == "Binary Search"


def test_agent_can_search_and_record_supported_learning(learning):
    service, plugin, _ = learning
    agent = plugin.ctx.require("agent")
    ask = next(
        extension
        for extension in agent.extensions
        if extension.roles == ("ask_instant",)
    )
    tools = {tool.name: tool for tool in ask.tools}
    result = tools["record_learning"].handler(
        {
            "parameters": {
                "topic": "Invariant",
                "level": "understand",
                "evidence": "The student explained the invariant with guidance.",
            },
            "student_source": lambda: ("I can follow this invariant now",),
        }
    )
    assert result["details"]["record_id"] == service.records()[0].id
    search = tools["learning_search"].handler({"parameters": {"query": "Invariant"}})
    rows = json.loads(search["content"][0]["text"])
    assert [row["id"] for row in rows] == [result["details"]["record_id"]]
    reviewer = next(
        extension
        for extension in agent.extensions
        if extension.roles == ("note_review",)
    )
    assert [tool.name for tool in reviewer.tools] == ["learning_search"]


def test_embedding_space_mismatch_is_not_hidden_by_keywords(learning, monkeypatch):
    service, plugin, settings = learning
    service.upsert("Alpha", "understand", "Evidence")
    settings.set_many(
        {
            "learning.embedding_base_url": "https://encoder.test/v1",
            "learning.embedding_model": "encoder",
        }
    )
    batches = iter(
        [
            EmbeddingBatch("served", np.asarray([[1, 0]], dtype=np.float32)),
            EmbeddingBatch("other", np.asarray([[1, 0]], dtype=np.float32)),
        ]
    )
    monkeypatch.setattr(plugin._encoder, "embed", lambda *args: next(batches))
    with pytest.raises(EmbeddingError):
        service.search("query", keywords=["Alpha"])
