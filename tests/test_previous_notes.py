from __future__ import annotations

import json
from types import SimpleNamespace

from core.ui import UIManager
from plugins.notes.pipeline import NotesPipeline
from plugins.settings.store import SettingsService, SettingsStore


class FakeLLM:
    def register_role(self, *args, **kwargs):
        return None

    def unregister_roles(self, *args, **kwargs):
        return None


def make_pipeline(tmp_path):
    settings = SettingsService(SettingsStore(tmp_path / "settings.json"))
    services = {"settings": settings, "agent": SimpleNamespace()}
    ctx = SimpleNamespace(
        data_dir=tmp_path,
        plugin_id="notes",
        require=services.__getitem__,
        register_service=services.__setitem__,
        events=SimpleNamespace(on=lambda *args, **kwargs: None),
        ui=UIManager(),
        llm=FakeLLM(),
    )
    pipeline = NotesPipeline()
    pipeline.setup(ctx)
    return pipeline


def write_session(tmp_path, sid, course, label, note):
    session = tmp_path / "sessions" / sid
    session.mkdir(parents=True)
    (session / "meta.json").write_text(
        json.dumps(
            {"meta": {"course_id": course, "class_label": label}}, ensure_ascii=False
        ),
        encoding="utf-8",
    )
    notes = session / "notes"
    notes.mkdir()
    (notes / "note_knowledge.md").write_text(note, encoding="utf-8")


def test_previous_notes_collects_same_course(tmp_path):
    pipeline = make_pipeline(tmp_path)
    try:
        write_session(
            tmp_path,
            "old-1",
            "calculus",
            "第二讲",
            "# 笔记\n\n## 极限\n\n- 极限的定义\n\n### 唯一性\n- 证明略\n",
        )
        write_session(tmp_path, "old-2", "calculus", "第一讲", "# 笔记\n")
        write_session(tmp_path, "other", "algebra", "第一讲", "# 笔记\n## 群\n")
        write_session(tmp_path, "current", "calculus", "第三讲", "")
        paths = pipeline.previous_notes("current")
        assert "previous_notes.md" in paths
        text = paths["previous_notes.md"].read_text(encoding="utf-8")
        assert "极限" in text
        assert "群" not in text
    finally:
        pipeline.teardown()


def test_previous_notes_skips_unknown_course(tmp_path):
    pipeline = make_pipeline(tmp_path)
    try:
        write_session(tmp_path, "current", "", "", "")
        assert pipeline.previous_notes("current") == {}
    finally:
        pipeline.teardown()
