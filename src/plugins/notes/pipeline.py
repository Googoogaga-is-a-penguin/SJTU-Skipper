from __future__ import annotations

import json
import math
import threading

from core.agent_types import AgentEventType, AgentToolName
from core.class_material import collect_material, render
from core.scheduler import (
    FileSpec,
    PhaseWorkspace,
    StepContext,
    StepGroupSpec,
    StepSpec,
    StepWorkspace,
    TaskState,
)
from core.settings_spec import SettingsSpec, SettingType
from core.workspace import FileWorkspace

from .material import chunk_material
from .prompts import (
    CHUNK,
    CHUNK_SYSTEM,
    LABELS,
    MODE_LABELS,
    NOTE_HEADERS,
    REVIEW,
    REVIEW_SYSTEM,
    SOURCE_FILENAME,
    SUPPLEMENT_LABELS,
    SYSTEM,
    WRITER,
    SupplementLevel,
    note_scope,
    supplement_scope,
)
from .types import GenerationState, NoteMode, NotePublication


class NotesPipeline:
    id = "notes"

    def setup(self, ctx, *, telemetry_scope=None):
        self.ctx = ctx
        self.settings = ctx.require("settings")
        self.agent = ctx.require("agent")
        self._lock = threading.RLock()
        self._active: dict[str, str] = {}
        self._closed = False
        for role, title in (
            ("note_chunk", "分段笔记"),
            ("note_writer", "笔记写作"),
            ("note_review", "笔记审阅"),
        ):
            ctx.llm.register_role(self.id, role, title)
        for key, default, kind, label, options in (
            ("chunks_enabled", True, SettingType.BOOL, "自动生成分段笔记", ()),
            ("chunk_seconds", 600, SettingType.INT, "分段时长（秒）", ()),
            ("overlap_seconds", 60, SettingType.INT, "前文时长（秒）", ()),
            ("concurrency", 16, SettingType.INT, "笔记任务并发数", ()),
            ("review_enabled", True, SettingType.BOOL, "审阅完整笔记", ()),
            ("review_max_rounds", 0, SettingType.INT, "审阅轮数上限（轮）", ()),
            (
                "generation_mode",
                NoteMode.DEFAULT,
                SettingType.SELECT,
                "笔记生成模式",
                tuple(MODE_LABELS.items()),
            ),
            (
                "supplement_level",
                SupplementLevel.NONE,
                SettingType.SELECT,
                "课外补充范围",
                tuple(SUPPLEMENT_LABELS.items()),
            ),
            (
                "chunk_system_prompt",
                CHUNK_SYSTEM,
                SettingType.TEXT,
                "分段笔记提示词",
                (),
            ),
            ("system_prompt", SYSTEM, SettingType.TEXT, "完整笔记提示词", ()),
            ("reviewer_prompt", REVIEW_SYSTEM, SettingType.TEXT, "笔记审阅提示词", ()),
        ):
            self.settings.register(
                SettingsSpec(
                    key=f"notes.{key}",
                    default=default,
                    type=kind,
                    label=label,
                    group="笔记",
                    options=options,
                )
            )
        ctx.scheduler.register_pool(
            self.id,
            "notes",
            "笔记写作",
            default_limit=max(1, int(self.setting("notes.concurrency", 16))),
        )
        ctx.events.on("scheduler.updated", self._on_scheduler)

    def setting(self, key, default=None):
        return self.settings.get(key, default)

    def _on_scheduler(self, event):
        if self._closed:
            return
        for phase in event.get("state", {}).get("phases", []):
            if phase["phase"] != "prepare" or phase["state"] != TaskState.COMPLETED:
                continue
            class_id = phase["class_id"]
            if not phase.get("meta", {}).get("auto_note", True):
                continue
            existing = self._phase(class_id)
            if existing is None and collect_material(self.ctx, class_id):
                self.generate(class_id)

    def _phase(self, class_id):
        return next(
            (
                p
                for p in self.ctx.scheduler.snapshot().phases
                if p.class_id == class_id and p.phase == "note"
            ),
            None,
        )

    def generate(
        self,
        class_id: str,
        instruction: str | None = None,
        resume_session: bool = False,
    ):
        with self._lock:
            if self._closed:
                raise RuntimeError("Notes service is closed")
            phase = self._phase(class_id)
            if phase is not None and phase.state != TaskState.COMPLETED:
                raise RuntimeError("Note generation is already scheduled")
            records = collect_material(self.ctx, class_id)
            metadata = self.ctx.class_dir(class_id) / "meta.json"
            meta = json.loads(metadata.read_text("utf-8")) if metadata.is_file() else {}
            duration = max(
                float(meta.get("duration") or 0),
                max(
                    (float(row.get("end") or row.get("start") or 0) for row in records),
                    default=0,
                ),
            )
            prepare = next(
                (
                    p
                    for p in self.ctx.scheduler.snapshot().phases
                    if p.class_id == class_id and p.phase == "prepare"
                ),
                None,
            )
            seconds = max(1, float(self.setting("notes.chunk_seconds", 600)))
            count = (
                max(1, math.ceil(duration / seconds))
                if self.setting("notes.chunks_enabled", True)
                else 0
            )
            reads = (
                FileSpec(phase="prepare", path="transcript.jsonl"),
                FileSpec(phase="prepare", path="visual.jsonl"),
            )
            groups = [
                StepGroupSpec(
                    "source",
                    (
                        StepSpec(
                            "source",
                            self._source,
                            reads=reads,
                            writes=(SOURCE_FILENAME,),
                        ),
                    ),
                )
            ]
            chunk_ids = []
            for index in range(count):
                group_id = f"chunk-{index:04d}"
                chunk_ids.append(group_id)

                def run(ctx, index=index):
                    self._chunk(
                        ctx,
                        index,
                        index * seconds,
                        min((index + 1) * seconds, duration),
                    )

                groups.append(
                    StepGroupSpec(
                        group_id,
                        (
                            StepSpec(
                                group_id,
                                run,
                                reads=(FileSpec(phase="note", path=SOURCE_FILENAME),),
                                writes=tuple(
                                    f"chunks/{index:04d}/{name}"
                                    for name in NOTE_HEADERS
                                ),
                                quota_fn=lambda ctx: {"notes": 1},
                            ),
                        ),
                        depends_on=("source",),
                    )
                )
            writer_reads = [FileSpec(phase="note", path=SOURCE_FILENAME)]
            writer_reads.extend(
                FileSpec(phase="note", path=f"chunks/{index:04d}/{name}")
                for index in range(count)
                for name in NOTE_HEADERS
            )
            if resume_session:
                writer_reads.extend(
                    FileSpec(phase="note", path=name) for name in NOTE_HEADERS
                )

            def write(ctx):
                self._final(ctx, instruction, resume_session)

            groups.append(
                StepGroupSpec(
                    "write",
                    (
                        StepSpec(
                            "write",
                            write,
                            reads=tuple(writer_reads),
                            writes=tuple(NOTE_HEADERS),
                            quota_fn=lambda ctx: {"notes": 1},
                        ),
                    ),
                    depends_on=tuple(chunk_ids) or ("source",),
                )
            )
            record = self.ctx.scheduler.create_phase(
                class_id,
                "note",
                groups,
                depends_on=("prepare",) if prepare else (),
                replace_completed=True,
                meta={"instruction": instruction, "resume_session": resume_session},
            )
        return {"ok": True, "phase": record.model_dump()}

    def _source(self, ctx: StepContext):
        records = collect_material(self.ctx, ctx.class_id)
        if not records:
            raise RuntimeError("No lecture material is available")
        ctx.workspace.path(SOURCE_FILENAME).write_text(
            render(records), encoding="utf-8"
        )

    def _run_agent(
        self,
        ctx: StepContext,
        workspace: FileWorkspace,
        role: str,
        system: str,
        prompt: str,
        review=None,
    ):
        with self._lock:
            if self._closed or ctx.is_cancelled():
                raise RuntimeError("Note generation cancelled")
            session = self.agent.create_session(
                name=f"{ctx.class_id}-{ctx.step_id}",
                class_id=ctx.class_id,
                workspace=workspace,
                role=role,
                system_prompt=system,
                tools=list(AgentToolName),
                meta={"review": review} if review else {},
            )
            self._active[session.id] = ctx.class_id

        def on_event(event):
            if ctx.is_cancelled():
                self.agent.cancel(session.id)
            self.ctx.events.emit(
                "agent.log.updated",
                class_id=ctx.class_id,
                phase="note",
                step_id=ctx.step_id,
                session_id=session.id,
                event=str(event.type),
                data=event.data,
            )
            if event.type == AgentEventType.FILE:
                self.ctx.events.emit("reader.updated", class_id=ctx.class_id)

        try:
            result = self.agent.run(session.id, prompt, on_event=on_event)
            if result.error:
                raise RuntimeError(result.error)
            if review and not result.review_passed:
                raise RuntimeError("The saved notes do not have a passing review")
            return result
        finally:
            self.agent.close(session.id)
            with self._lock:
                self._active.pop(session.id, None)

    def _chunk(self, ctx: StepContext, index: int, start: float, end: float):
        records = collect_material(self.ctx, ctx.class_id)
        core, context = chunk_material(
            records, start, end, float(self.setting("notes.overlap_seconds", 60))
        )
        if index == 0:
            core.extend(row for row in records if row.get("start") is None)
        # Each chunk has a separate draft directory and publishes only its declared files.
        with StepWorkspace(
            self.ctx.data_dir, ctx.class_id, "note", f"chunk-source-{index}"
        ) as draft:
            files = {SOURCE_FILENAME: ctx.workspace.path(SOURCE_FILENAME)}
            for name, content in (
                ("source.md", render(core)),
                ("context.md", render(context)),
            ):
                files[name] = draft.path(name)
                files[name].write_text(content, encoding="utf-8")
            readonly = tuple(files)
            for name, header in NOTE_HEADERS.items():
                files[name] = draft.path(name)
                files[name].write_text(header, encoding="utf-8")
            if core:
                self._run_agent(
                    ctx,
                    FileWorkspace(files, readonly=readonly),
                    "note_chunk",
                    self.setting("notes.chunk_system_prompt", CHUNK_SYSTEM)
                    or CHUNK_SYSTEM,
                    CHUNK,
                )
                self._validate(files)
            for name in NOTE_HEADERS:
                target = ctx.workspace.path(f"chunks/{index:04d}/{name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(files[name].read_bytes())

    def _final(self, ctx: StepContext, instruction: str | None, resume_session: bool):
        files = {SOURCE_FILENAME: ctx.workspace.path(SOURCE_FILENAME)}
        index = []
        for path in sorted(ctx.workspace.tmp_dir.glob("chunks/*/*.md")):
            logical = path.relative_to(ctx.workspace.tmp_dir).as_posix()
            files[logical] = path
            index.append(logical)
        files["index.md"] = ctx.workspace.path("index.md")
        files["index.md"].write_text("\n".join(index), encoding="utf-8")
        readonly = tuple(files)
        for name, header in NOTE_HEADERS.items():
            files[name] = ctx.workspace.path(name)
            if not resume_session or not files[name].is_file():
                files[name].write_text(header, encoding="utf-8")
        scope = note_scope(str(self.setting("notes.generation_mode", NoteMode.DEFAULT)))
        supplement = supplement_scope(
            str(self.setting("notes.supplement_level", SupplementLevel.NONE))
        )
        requirements = f"{scope}\n\n{supplement}"
        review = None
        if self.setting("notes.review_enabled", True):
            review = {
                "prompt": REVIEW,
                "role": "note_review",
                "system": f"{self.setting('notes.reviewer_prompt', REVIEW_SYSTEM) or REVIEW_SYSTEM}\n\n{requirements}",
                "maxRounds": int(self.setting("notes.review_max_rounds", 0)),
                "targets": list(NOTE_HEADERS),
                "sources": [SOURCE_FILENAME],
            }
        prompt = instruction or WRITER
        if review:
            prompt += (
                "\n保存文稿后调用 request_review．每次修改后再次调用，直到审阅通过．"
            )
        self._run_agent(
            ctx,
            FileWorkspace(files, readonly=readonly),
            "note_writer",
            f"{self.setting('notes.system_prompt', SYSTEM) or SYSTEM}\n\n{requirements}",
            prompt,
            review,
        )
        self._validate(files)
        self.ctx.events.emit("reader.updated", class_id=ctx.class_id)

    @staticmethod
    def _validate(files):
        if not any(
            any(
                line.strip() and not line.lstrip().startswith("#")
                for line in files[name].read_text("utf-8").splitlines()
            )
            for name in NOTE_HEADERS
        ):
            raise RuntimeError("The note agent produced no body text")

    def status(self, class_id=None):
        phase = self._phase(class_id) if class_id else None
        return {
            "generation_state": GenerationState.GENERATING
            if phase and phase.state != TaskState.COMPLETED
            else GenerationState.FINISHED
            if phase
            else GenerationState.NOT_STARTED,
            "phase": phase.model_dump() if phase else None,
        }

    def stop(self, class_id):
        with self._lock:
            sessions = [sid for sid, owner in self._active.items() if owner == class_id]
        for session in sessions:
            self.agent.cancel(session)
        self.ctx.scheduler.cancel_phase(class_id, "note")
        return {"ok": True}

    def source_path(self, class_id):
        path = PhaseWorkspace(self.ctx.data_dir, class_id, "note").resolve(
            SOURCE_FILENAME
        )
        return path if path.is_file() else None

    @staticmethod
    def note_files(kind=NotePublication.FINAL):
        prefix = "chunk_note" if kind == NotePublication.CHUNK else "note"
        return {key: (f"{prefix}_{key}.md", label) for key, label in LABELS.items()}

    def teardown(self):
        with self._lock:
            self._closed = True
            sessions = tuple(self._active)
        for session in sessions:
            self.agent.cancel(session)
