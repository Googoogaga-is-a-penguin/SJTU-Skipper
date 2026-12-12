"""Generate Manim recaps from published lecture notes."""

import json
import logging
import re
from dataclasses import replace
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic

from core.plugin import Plugin
from core.ui import BlockType

from .lecture_video.progress import observe_stages
from .lecture_video.service import generate_concise
from .model import configured_model

log = logging.getLogger(__name__)


class ManimVideoPlugin(Plugin):
    id = "manim-video"
    requires = ("llm",)
    page = "manim:video"

    def setup(self, ctx):
        self.ctx = ctx
        self.llm = ctx.require("llm")
        self.lock = Lock()
        self.active = None
        self.started_at = 0.0
        self.selected = ""
        self.status = {}
        ctx.ui.add_page(self.page, "Manim 视频", render=self.render, plugin_id=self.id)
        ctx.ui.register_command("manim.debug", "Manim 视频", category="调试",
                                page_id=self.page, order=22, plugin_id=self.id)
        ctx.ui.register_action("manim-video.select", self.select, plugin_id=self.id)
        ctx.ui.register_action("manim-video.generate", self.start, plugin_id=self.id)

    def lecture(self, sid):
        if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", sid):
            raise ValueError("会话路径无效。")
        root = (self.ctx.data_dir / "sessions").resolve()
        session = root / sid
        notes = (session / "notes" / "note_knowledge.md").resolve()
        if not notes.is_relative_to(session):
            raise ValueError("会话路径无效。")
        if not notes.is_file() or not notes.stat().st_size:
            raise ValueError("该会话还没有发布知识讲义。")
        return session, notes

    def published_lectures(self):
        root = self.ctx.data_dir / "sessions"
        choices = []
        for path in sorted(root.glob("*/notes/note_knowledge.md"), reverse=True):
            sid = path.parents[1].name
            try:
                session, _ = self.lecture(sid)
            except (ValueError, OSError):
                continue
            label = sid
            try:
                document = json.loads((session / "meta.json").read_text(encoding="utf-8"))
                meta = document.get("meta", {})
                title = " · ".join(
                    str(meta[key]) for key in ("course_name", "title") if meta.get(key)
                )
                if title:
                    label = f"{title}（{sid}）"
            except (OSError, ValueError, AttributeError):
                pass
            choices.append({"value": sid, "label": label})
        return choices

    def select(self, payload):
        sid = payload.get("session_id")
        try:
            self.lecture(sid)
        except (ValueError, OSError) as exc:
            return {"ok": False, "message": str(exc)}
        with self.lock:
            self.selected = sid
        return {"ok": True, "refresh": True}

    def render(self):
        choices = self.published_lectures()
        if not choices:
            return [{"type": BlockType.TEXT, "text": "还没有已发布的知识讲义。请先在课程笔记页生成并发布讲义。"}]
        available = {item["value"] for item in choices}
        current = self.ctx.streams.notes_session_id
        with self.lock:
            sid = next(
                (candidate for candidate in (self.selected, current) if candidate in available),
                choices[0]["value"],
            )
        session = self.ctx.data_dir / "sessions" / sid
        with self.lock:
            active = self.active
            status = self.status.get(sid, "使用「设置 → 模型 → Manim 视频」中的角色配置。")
            if active == sid:
                minutes = int((monotonic() - self.started_at) / 60)
                status = f"{status} · 已运行 {minutes} 分钟"
        blocks = [
            {
                "type": BlockType.FORM,
                "action": "manim-video.select",
                "submit_label": "切换讲义",
                "fields": [{
                    "key": "session_id",
                    "label": "已发布讲义",
                    "type": "select",
                    "options": choices,
                    "value": sid,
                }],
            },
            {"type": BlockType.TEXT, "text": status},
        ]
        if active is not None and active != sid:
            blocks.append({"type": BlockType.TEXT, "text": "另一个会话正在生成 Manim 视频。"})
        if active is None:
            blocks.append({"type": BlockType.BUTTONS, "buttons": [
                {"label": "生成精简视频", "action": "manim-video.generate",
                 "value": {"session_id": sid}},
            ]})
        folder = session / "manim"
        prefix = f"/api/artifacts/{sid}/manim"
        if (folder / "video.mp4").is_file():
            player = {"type": BlockType.VIDEO, "src": f"{prefix}/video.mp4"}
            if (folder / "subtitles.vtt").is_file():
                player["subtitles"] = f"{prefix}/subtitles.vtt"
            blocks.append(player)
        return blocks

    def start(self, payload):
        sid = payload.get("session_id")
        try:
            session, notes = self.lecture(sid)
        except (ValueError, OSError) as exc:
            return {"ok": False, "message": str(exc)}
        with self.lock:
            if self.active is not None:
                return {"ok": False, "message": "已有 Manim 任务正在生成。"}
            self.selected = sid
            self.active = sid
            self.started_at = monotonic()
            self.status[sid] = "正在检查模型和渲染环境"
        Thread(target=self.generate, args=(sid, session, notes), daemon=True).start()
        return {"ok": True, "refresh": True}

    def update_stage(self, sid, stage):
        with self.lock:
            self.status[sid] = stage
        self.ctx.ui.refresh("manim-video.progress")

    def generate(self, sid, session, notes):
        message = "视频生成中断。"
        try:
            settings, transport = configured_model(self.llm)
            with observe_stages(lambda stage: self.update_stage(sid, stage)):
                result = generate_concise(
                    notes, self.ctx.data_dir / "manim-runs" / sid / "concise",
                    settings=replace(settings, workers="all"), transport=transport,
                )
            if result["status"] == "failed":
                message = result["error"]
            else:
                self.update_stage(sid, "发布成片与字幕")
                public = session / "manim"
                public.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=public) as directory:
                    scratch = Path(directory)
                    copyfile(result["video"], scratch / "video.mp4")
                    srt = Path(result["subtitles"]).read_text(encoding="utf-8")
                    vtt = re.sub(
                        r"^\d+:\d{2}:\d{2},\d{3} --> \d+:\d{2}:\d{2},\d{3}$",
                        lambda match: match[0].replace(",", "."),
                        srt,
                        flags=re.M,
                    )
                    (scratch / "subtitles.vtt").write_text(f"WEBVTT\n\n{vtt}\n", encoding="utf-8")
                    (scratch / "subtitles.vtt").replace(public / "subtitles.vtt")
                    (scratch / "video.mp4").replace(public / "video.mp4")
                message = "已生成精简视频。"
                if result["status"] == "assembled_with_warnings":
                    message += "自动验收保留了质量提示，请查看成片。"
        except RuntimeError as exc:
            message = str(exc)
        except Exception:
            log.exception("Manim video generation failed for session %s", sid)
            message = "视频生成失败，请查看服务日志。"
        finally:
            with self.lock:
                self.status[sid] = message
                self.active = None
            self.ctx.ui.refresh("manim-video.completed")

    def teardown(self):
        self.ctx.ui.unregister_action("manim-video.select")
        self.ctx.ui.unregister_action("manim-video.generate")
        self.ctx.ui.unregister_command("manim.debug")
        self.ctx.ui.remove_page(self.page)
