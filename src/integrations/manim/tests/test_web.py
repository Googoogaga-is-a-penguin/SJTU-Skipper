from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.agent_types import AgentRole, IpcMethod
from integrations.manim import web
from integrations.manim.lecture_video.llm import Client, TransientAPIError
from integrations.manim.lecture_video.progress import report_stage
from integrations.manim.model import configured_model


def test_debug_page_uses_configured_model_and_publishes_subtitles(tmp_path, monkeypatch):
    folder = "manim"
    for key in ("DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL"):
        monkeypatch.delenv(key, raising=False)
    session = tmp_path / "sessions" / "demo"
    notes = session / "notes" / "note_knowledge.md"
    notes.parent.mkdir(parents=True)
    notes.write_text("# 已发布讲义", encoding="utf-8")
    video = tmp_path / "generated.mp4"
    video.write_bytes(b"mock media")
    srt = tmp_path / "subtitles.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:03,250\n讲义内容 1,000 件\n", encoding="utf-8")
    catalog = {
        "roles": {"manim_video": {"provider": "saved", "model": "v1", "thinkingLevel": "xhigh"}},
        "providers": [{"id": "saved", "configured": True, "baseUrl": "https://example.invalid",
                       "models": [{"id": "v1", "input": ["image", "text"], "maxTokens": 8192}]}],
    }
    llm = Mock()
    llm.call.side_effect = [catalog, {"content": "Outline", "finish_reason": "stop"}]

    def generate(input_path, output_root, *, settings, transport):
        assert input_path == notes
        assert output_root == tmp_path / "manim-runs" / "demo" / "concise"
        assert settings.model == "saved/v1"
        assert settings.workers == "all"
        report_stage("分镜并行处理（7 路），已完成 3/7 个镜头")
        assert any("已完成 3/7 个镜头 · 已运行 " in block.get("text", "")
                   for block in plugin.render())
        client = Client(settings, tmp_path / "cache", [], lambda: None, transport=transport)
        assert client.call("course-understanding", "Plan from notes", {"source": "讲义"}) == "Outline"
        return {"status": "assembled_with_warnings", "video": video, "subtitles": srt}

    monkeypatch.setattr(web, "generate_concise", generate)
    monkeypatch.setattr(
        web, "Thread", lambda target, args, daemon: SimpleNamespace(start=lambda: target(*args)),
    )
    plugin = web.ManimVideoPlugin()
    plugin.setup(SimpleNamespace(
        data_dir=tmp_path, streams=SimpleNamespace(notes_session_id="demo"), ui=Mock(),
        require=lambda name: {"llm": llm}[name],
    ))

    legacy = session / "manim" / "detailed" / "video.mp4"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"previous detailed export")
    assert [b["action"] for block in plugin.render() for b in block.get("buttons", [])] == [
        "manim-video.generate",
    ]
    assert all(block["type"] != "video" for block in plugin.render())
    button, = [b for block in plugin.render() for b in block.get("buttons", [])]
    assert plugin.start(button["value"])["ok"]
    method, = llm.call.call_args.args
    params = llm.call.call_args.kwargs
    assert method == IpcMethod.GENERATE
    assert params["role"] == AgentRole.MANIM_VIDEO
    assert params["expected_model"] == "saved/v1"
    assert params["expected_reasoning"] == "xhigh"
    assert params["max_tokens"] == 8192
    assert params["timeout_ms"] == 600_000
    assert "api_key" not in params
    assert (session / folder / "video.mp4").read_bytes() == b"mock media"
    track = (session / folder / "subtitles.vtt").read_text(encoding="utf-8")
    assert track.startswith("WEBVTT\n\n1\n00:00:00.000 --> 00:00:03.250")
    assert "讲义内容 1,000 件" in track
    assert any(block.get("subtitles") == f"/api/artifacts/demo/{folder}/subtitles.vtt"
               for block in plugin.render())
    assert any("质量提示" in block.get("text", "") for block in plugin.render())
    assert legacy.read_bytes() == b"previous detailed export"
    plugin.teardown()



def test_old_published_notes_can_be_selected_when_current_session_has_no_handout(tmp_path, monkeypatch):
    sessions = tmp_path / "sessions"
    for sid in ("20261211-old", "20261212-old", "20261213-current"):
        folder = sessions / sid / "notes"
        folder.mkdir(parents=True)
        (folder / "instant_note_knowledge.md").write_text("# 分段笔记", encoding="utf-8")
        if sid.endswith("-old"):
            (folder / "note_knowledge.md").write_text("# 发布讲义", encoding="utf-8")
    plugin = web.ManimVideoPlugin()
    plugin.setup(SimpleNamespace(
        data_dir=tmp_path, streams=SimpleNamespace(notes_session_id="20261213-current"),
        ui=Mock(), require=Mock(),
    ))
    generate = Mock()
    monkeypatch.setattr(plugin, "generate", generate)
    monkeypatch.setattr(
        web, "Thread", lambda target, args, daemon: SimpleNamespace(start=lambda: target(*args)),
    )

    field = plugin.render()[0]["fields"][0]
    assert field["value"] == "20261212-old"
    assert [option["value"] for option in field["options"]] == ["20261212-old", "20261211-old"]
    assert not plugin.start({"session_id": "20261213-current"})["ok"]
    assert not plugin.select({"session_id": "../20261211-old"})["ok"]
    assert plugin.select({"session_id": "20261211-old"})["ok"]

    button, = [b for block in plugin.render() for b in block.get("buttons", [])]
    assert button["value"] == {"session_id": "20261211-old"}
    assert plugin.start(button["value"])["ok"]
    old = sessions / "20261211-old"
    generate.assert_called_once_with(old.name, old, old / "notes" / "note_knowledge.md")
    plugin.teardown()



def test_long_web_request_reports_timeout_without_recomputing_cached_outline(tmp_path):
    catalog = {
        "roles": {"manim_video": {"provider": "saved", "model": "v1"}},
        "providers": [{"id": "saved", "configured": True, "baseUrl": "https://example.invalid",
                       "models": [{"id": "v1", "input": ["text"]}]}],
    }
    llm = Mock()
    llm.call.side_effect = [
        catalog, {"content": "Outline", "finish_reason": "stop"},
        {"error": {"code": "generation_timeout"}},
    ]
    settings, transport = configured_model(llm)
    ledger = []
    client = Client(settings, tmp_path, ledger, lambda: None, transport=transport)
    assert client.call("course-understanding", "Plan", {}) == "Outline"
    with pytest.raises(TransientAPIError, match="精简分镜阶段的模型请求超过 600 秒"):
        client.call("concise-director", "Plan", {})
    assert client.call("course-understanding", "Plan", {}) == "Outline"
    assert llm.call.call_count == 3
    assert ledger[-1]["status"] == "failed"
