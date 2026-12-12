from __future__ import annotations

import json

import pytest

from core.scheduler import PhaseWorkspace, StepWorkspace


def publish(tmp_path, name, text, phase="note"):
    path = PhaseWorkspace(tmp_path, "lecture", phase).resolve(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_reader_lists_published_chunks_and_temporary_drafts(tmp_path, reader):
    publish(tmp_path, "note_knowledge.md", "# Knowledge\nPublished")
    publish(tmp_path, "chunks/0000/note_knowledge.md", "Chunk")
    publish(tmp_path, "source.md", "Not a note")
    with StepWorkspace(tmp_path, "lecture", "note", "write") as draft:
        draft.path("note_knowledge.md").write_text("Draft", encoding="utf-8")
        documents = reader.list_documents("lecture")
        assert [item["path"] for item in documents["published"]] == [
            "note_knowledge.md"
        ]
        assert [item["path"] for item in documents["chunks"]] == [
            "chunks/0000/note_knowledge.md"
        ]
        (item,) = documents["drafts"]
        content = reader.get_content(
            "lecture", "draft", "note", item["path"], step_id=item["step_id"]
        )
        assert content["markdown"] == draft.path("note_knowledge.md").read_text()
        assert content["readonly"] is True
    assert reader.list_documents("lecture")["drafts"] == []
    with pytest.raises(ValueError):
        reader.get_content(
            "lecture", "draft", "note", item["path"], step_id=item["step_id"]
        )


def test_reader_preserves_markdown_and_footnotes(tmp_path, reader):
    text = (
        "# Heading\n\n" + "Paragraph.\n" * 1000 + "Footnote[^a]\n\n[^a]: Definition\n"
    )
    publish(tmp_path, "note_knowledge.md", text)
    content = reader.get_content("lecture", "published", "note", "note_knowledge.md")
    assert content["markdown"] == text
    assert content["qa_items"] == []


@pytest.mark.parametrize(
    "path", ["missing.md", "../other/note_knowledge.md", "/etc/passwd"]
)
def test_reader_rejects_unknown_document(tmp_path, reader, path):
    publish(tmp_path, "note_knowledge.md", "Text")
    with pytest.raises(ValueError):
        reader.get_content("lecture", "published", "note", path)


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (20, 40, [(1, 20, 40)]),
        (50, 80, [(1, 50, 60), (2, 0, 20)]),
        (60, 80, [(2, 0, 20)]),
        (110, 120, [(2, 50, 60)]),
    ],
)
def test_chunk_video_ranges(tmp_path, reader, start, end, expected):
    reader._plugin.ctx.scheduler.create_phase(
        "lecture",
        "prepare",
        [],
        meta={"parts": [{"start": 0, "end": 60}, {"start": 60, "end": 120}]},
    )
    path = publish(tmp_path, "chunks/0000/note_knowledge.md", "Chunk", "prepare")
    (path.parent / "interval.json").write_text(json.dumps({"start": start, "end": end}))
    with StepWorkspace(tmp_path, "lecture", "prepare", "live_notes") as draft:
        target = draft.path("chunks/0000/note_knowledge.md")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("Chunk")
        documents = reader.list_documents("lecture")
        assert documents["drafts"] == []
        (item,) = documents["chunks"]
        assert [
            (row["video_number"], row["start"], row["end"])
            for row in item["video_ranges"]
        ] == expected
