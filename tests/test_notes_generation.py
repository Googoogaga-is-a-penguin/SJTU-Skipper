from plugins.notes.material import chunk_material


def test_read_log_ignores_partial_trailing_line(tmp_path):
    from core.class_material import read_log

    path = tmp_path / "transcript.jsonl"
    path.write_text(
        '{"start": 0, "end": 1, "text": "ok"}\n{"start": 1, "end": 2, "text": "partial',
        encoding="utf-8",
    )
    assert [record["text"] for record in read_log(path)] == ["ok"]

    path.write_text(
        '{"start": 0, "end": 1, "text": "ok"}\n'
        "not-json\n"
        '{"start": 2, "end": 3, "text": "later"}\n',
        encoding="utf-8",
    )
    assert [record["text"] for record in read_log(path)] == ["ok", "later"]


def test_overlap_does_not_duplicate_core():
    records = [
        {
            "start": 550,
            "end": 610,
            "text": "long proof",
            "stream": "transcript",
        },
        {
            "start": 600,
            "end": 620,
            "text": "continuation",
            "stream": "transcript",
        },
        {
            "start": 300,
            "end": 320,
            "text": "board premise",
            "stream": "visual",
        },
    ]
    first, _ = chunk_material(records, 0, 600, 60)
    second, context = chunk_material(records, 600, 1200, 60)
    assert [r["start"] for r in first] == [550, 300]
    assert [r["start"] for r in second] == [600]
    assert {r["start"] for r in context} == {550, 300}
