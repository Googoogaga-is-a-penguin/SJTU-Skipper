import json

from core.scheduler import PhaseWorkspace
from tests.test_reader import publish


def test_reader_merges_separate_qa_without_changing_note(tmp_path, reader):
    note = publish(tmp_path, "note_knowledge.md", "# Note\nFormula $a+b$\n")
    items = [
        {
            "id": "parent",
            "target_path": "note_knowledge.md",
            "question": "Why?",
            "answer": "Because",
            "parent_qa_id": None,
        },
        {
            "id": "child",
            "target_path": "note_knowledge.md",
            "question": "How?",
            "answer": "Thus",
            "parent_qa_id": "parent",
        },
        {"id": "other", "target_path": "note_notice.md", "question": "When?"},
    ]
    path = PhaseWorkspace(tmp_path, "lecture", "ask").resolve("qa.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items), encoding="utf-8")
    original = note.read_bytes()
    result = reader.get_content("lecture", "published", "note", "note_knowledge.md")
    assert [item["id"] for item in result["qa_items"]] == ["parent", "child"]
    assert result["qa_items"][1]["parent_qa_id"] == "parent"
    assert note.read_bytes() == original
    assert result["markdown"].encode() == original
