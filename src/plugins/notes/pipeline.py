from __future__ import annotations

import json
import threading

from core.agent_types import AgentEventType, AgentToolName
from core.class_material import collect_material, read_log, render
from core.scheduler import (
    FileSpec,
    PhaseWorkspace,
    StepContext,
    StepGroupSpec,
    StepSpec,
    TaskState,
)
from core.settings_spec import SettingsSpec, SettingType
from core.workspace import FileWorkspace

from .prompts import (
    CHUNK,
    CHUNK_SYSTEM,
    LABELS,
    MODE_LABELS,
    NOTE_HEADERS,
    REVIEW,
    REVIEW_SYSTEM,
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
        self._live_condition = threading.Condition()
        self._live_progress = {}
        self._live_reports = {}
        for event in ("stt.updated", "vlm.updated"):
            ctx.events.on(event, self._on_live_material)
        for role, title in (
            ("note_chunk", "分段笔记"),
            ("note_writer", "笔记写作"),
            ("note_review", "笔记审阅"),
        ):
            ctx.llm.register_role(self.id, role, title)
        for key, default, kind, label, options, section, order in (
            (
                "chunks_enabled",
                True,
                SettingType.BOOL,
                "自动生成分段笔记",
                (),
                "分段笔记",
                0,
            ),
            (
                "chunk_seconds",
                600,
                SettingType.INT,
                "分段时长（秒）",
                (),
                "分段笔记",
                10,
            ),
            (
                "overlap_seconds",
                60,
                SettingType.INT,
                "前文时长（秒）",
                (),
                "分段笔记",
                20,
            ),
            (
                "review_enabled",
                True,
                SettingType.BOOL,
                "审阅完整笔记",
                (),
                "笔记审阅",
                200,
            ),
            (
                "review_max_rounds",
                0,
                SettingType.INT,
                "审阅轮数上限（轮）",
                (),
                "笔记审阅",
                210,
            ),
            (
                "generation_mode",
                NoteMode.DEFAULT,
                SettingType.SELECT,
                "笔记生成模式",
                tuple(MODE_LABELS.items()),
                "完整笔记",
                100,
            ),
            (
                "supplement_level",
                SupplementLevel.NONE,
                SettingType.SELECT,
                "课外补充范围",
                tuple(SUPPLEMENT_LABELS.items()),
                "完整笔记",
                110,
            ),
            (
                "chunk_system_prompt",
                CHUNK_SYSTEM,
                SettingType.TEXT,
                "分段笔记提示词",
                (),
                "分段笔记",
                30,
            ),
            (
                "system_prompt",
                SYSTEM,
                SettingType.TEXT,
                "完整笔记提示词",
                (),
                "完整笔记",
                120,
            ),
            (
                "reviewer_prompt",
                REVIEW_SYSTEM,
                SettingType.TEXT,
                "笔记审阅提示词",
                (),
                "笔记审阅",
                220,
            ),
        ):
            self.settings.register(
                SettingsSpec(
                    key=f"notes.{key}",
                    default=default,
                    type=kind,
                    label=label,
                    group="笔记",
                    options=options,
                    section=section,
                    order=order,
                    visible_when=("notes.chunks_enabled", (True,))
                    if key
                    in ("chunk_seconds", "overlap_seconds", "chunk_system_prompt")
                    else ("notes.review_enabled", (True,))
                    if key in ("review_max_rounds", "reviewer_prompt")
                    else None,
                )
            )
        ctx.scheduler.register_phase_factory(
            "note",
            lambda record: self._plan(
                record.class_id,
                record.meta.get("instruction"),
            )[0],
        )

    def setting(self, key, default=None):
        return self.settings.get(key, default)

    def _phase(self, class_id):
        return next(
            (
                p
                for p in self.ctx.scheduler.snapshot().phases
                if p.class_id == class_id and p.phase == "note"
            ),
            None,
        )

    def _plan(
        self,
        class_id: str,
        instruction: str | None = None,
    ):
        with self._lock:
            if self._closed:
                raise RuntimeError("Notes service is closed")
            prepare = next(
                (
                    p
                    for p in self.ctx.scheduler.snapshot().phases
                    if p.class_id == class_id and p.phase == "prepare"
                ),
                None,
            )
            prepare_root = PhaseWorkspace(self.ctx.data_dir, class_id, "prepare")
            if prepare is None:
                chunk_paths = {
                    name
                    for name in prepare_root.list_files()
                    if name.startswith("chunks/") and name.endswith(".md")
                }
            else:
                chunk_paths = {
                    name
                    for group in prepare.groups
                    for step in group.steps
                    for name in step.writes
                    if name == "chunks"
                    or (name.startswith("chunks/") and name.endswith(".md"))
                }
            source = StepGroupSpec(
                "source",
                (
                    StepSpec(
                        "source",
                        self._source,
                        reads=(
                            FileSpec(phase="prepare", path="transcript.jsonl"),
                            FileSpec(phase="prepare", path="visual.jsonl"),
                        ),
                        writes=("lecture_source.md",),
                    ),
                ),
            )
            writer_reads = [FileSpec(phase="note", path="lecture_source.md")]
            writer_reads.extend(
                FileSpec(phase="prepare", path=name) for name in sorted(chunk_paths)
            )
            writer_reads.extend(
                FileSpec(phase="note", path=name) for name in NOTE_HEADERS
            )

            def write(ctx):
                self._final(ctx, instruction)

            writer = StepGroupSpec(
                "write",
                (
                    StepSpec(
                        "write",
                        write,
                        reads=tuple(writer_reads),
                        writes=tuple(NOTE_HEADERS),
                        quota_fn=lambda ctx: {"llm": 1},
                    ),
                ),
                depends_on=("source",),
            )
            return [source, writer], ("prepare",)

    def chunk_group(self, index, start, end, context_start, reads, dependencies):
        step_id = f"chunk_note_{index:04d}"

        def run(ctx):
            duration = end - start if end is not None else None
            ctx.report_progress(0, duration, "seconds")
            self._chunk(ctx, index, start, end, context_start, reads)
            if not ctx.is_cancelled() and duration is not None:
                ctx.report_progress(duration, duration, "seconds")

        return StepGroupSpec(
            step_id,
            (
                StepSpec(
                    step_id,
                    run,
                    reads=tuple(reads),
                    writes=(
                        *(f"chunks/{index:04d}/{name}" for name in NOTE_HEADERS),
                        f"chunks/{index:04d}/interval.json",
                    ),
                    quota_fn=lambda ctx: {"llm": 1},
                    meta={"start": start, "end": end, "context_start": context_start},
                ),
            ),
            depends_on=tuple(dependencies),
        )

    def _on_live_material(self, event):
        with self._live_condition:
            progress = self._live_progress.get(event.get("class_id"))
            stream = str(event.type).split(".", 1)[0]
            if progress is None or stream not in progress:
                return
            current = progress[stream]
            current[0] = max(current[0], float(event.get("end", 0)))
            current[1] = current[1] or bool(event.get("final", False))
            self._live_condition.notify_all()
            report = self._live_reports.get(event.get("class_id"))
            if report is not None:
                ctx, completed = report
                ctx.report_progress(
                    completed, max(value[0] for value in progress.values()), "seconds"
                )

    def live_step(self, meta, stt, vlm):
        class_id = meta["class_id"]
        streams = tuple(
            name
            for name, service in (("stt", stt), ("vlm", vlm))
            if service is not None
        )
        with self._live_condition:
            self._live_progress[class_id] = {name: [0.0, False] for name in streams}

        def run(ctx):
            self._live(ctx, meta)

        return StepSpec(
            "live_notes",
            run,
            writes=("chunks",),
            quota_fn=lambda ctx: {"llm": 1},
        )

    def _live(self, ctx, meta):
        seconds = max(
            1.0,
            float(
                meta.get(
                    "notes_chunk_seconds", self.setting("notes.chunk_seconds", 600)
                )
            ),
        )
        overlap = max(
            0.0,
            float(
                meta.get(
                    "notes_overlap_seconds", self.setting("notes.overlap_seconds", 60)
                )
            ),
        )
        published = PhaseWorkspace(self.ctx.data_dir, ctx.class_id, ctx.phase)
        index = 0
        with self._live_condition:
            self._live_reports[ctx.class_id] = (ctx, 0.0)
            received = max(
                (value[0] for value in self._live_progress[ctx.class_id].values()),
                default=0.0,
            )
            ctx.report_progress(0, received, "seconds")

        def wake():
            with self._live_condition:
                self._live_condition.notify_all()

        remove_cancel = ctx.on_cancel(wake)
        try:
            while not ctx.is_cancelled():
                with self._live_condition:
                    progress = self._live_progress[ctx.class_id]

                    def ready(progress=progress, index=index):
                        return (
                            ctx.is_cancelled()
                            or self._closed
                            or not progress
                            or all(value[1] for value in progress.values())
                            or min(
                                value[0] if not value[1] else float("inf")
                                for value in progress.values()
                            )
                            >= (index + 1) * seconds
                        )

                    self._live_condition.wait_for(ready)
                    if ctx.is_cancelled() or self._closed:
                        return
                    final = all(value[1] for value in progress.values())
                    end = (
                        max((value[0] for value in progress.values()), default=0.0)
                        if final
                        else (index + 1) * seconds
                    )
                start = index * seconds
                if end <= start:
                    return
                finish = min((index + 1) * seconds, end)
                names = tuple(f"chunks/{index:04d}/{name}" for name in NOTE_HEADERS)
                if not all(published.resolve(name).is_file() for name in names):
                    records = collect_material(self.ctx, ctx.class_id)
                    self._chunk(
                        ctx,
                        index,
                        start,
                        finish,
                        max(0, start - overlap),
                        (),
                        records=records,
                    )
                    if ctx.is_cancelled():
                        return
                    ctx.workspace.commit((*names, f"chunks/{index:04d}/interval.json"))
                    self.ctx.events.emit("reader.updated", class_id=ctx.class_id)
                index += 1
                with self._live_condition:
                    self._live_reports[ctx.class_id] = (ctx, finish)
                    received = max(
                        (value[0] for value in progress.values()), default=0.0
                    )
                    ctx.report_progress(finish, received, "seconds")
                if final and finish >= end:
                    return
        finally:
            remove_cancel()
            with self._live_condition:
                self._live_progress.pop(ctx.class_id, None)
                self._live_reports.pop(ctx.class_id, None)

    @staticmethod
    def _material(ctx, reads):
        records = []
        for spec in reads:
            stream = (
                "visual"
                if spec.path.startswith("vlm/") or spec.path == "visual.jsonl"
                else "transcript"
            )
            for row in read_log(ctx.workspace.read_path(spec)):
                if row.get("error") and not row.get("text"):
                    error = row["error"]
                    row = {
                        **row,
                        "text": error.get("message", str(error))
                        if isinstance(error, dict)
                        else str(error),
                    }
                if str(row.get("text", "")).strip():
                    records.append({**row, "stream": stream, "origin": ctx.class_id})
        records.sort(key=lambda row: (float(row.get("start") or 0), row["stream"]))
        return records

    def generate(self, class_id, instruction=None):
        with self._lock:
            groups, depends_on = self._plan(class_id, instruction)
            record = self.ctx.scheduler.create_phase(
                class_id,
                "note",
                groups,
                depends_on=depends_on,
                replace_completed=True,
                meta={"instruction": instruction},
            )
        return {"ok": True, "phase": record.model_dump()}

    def _source(self, ctx: StepContext):
        records = self._material(
            ctx,
            (
                FileSpec(phase="prepare", path="transcript.jsonl"),
                FileSpec(phase="prepare", path="visual.jsonl"),
            ),
        )
        if not records:
            raise RuntimeError("No lecture material is available")
        ctx.workspace.path("lecture_source.md").write_text(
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
            arguments = {
                "name": f"{ctx.class_id}-{ctx.step_id}",
                "class_id": ctx.class_id,
                "workspace": workspace,
                "role": role,
                "system_prompt": system,
                "tools": list(AgentToolName),
                "meta": {
                    "phase": ctx.phase,
                    "step_id": ctx.step_id,
                    **({"review": review} if review else {}),
                },
            }
            session = self.agent.create_session(**arguments)
            self._active[session.id] = ctx.class_id
        remove_cancel = ctx.on_cancel(lambda: self.agent.cancel(session.id))

        def on_event(event):
            if ctx.is_cancelled():
                self.agent.cancel(session.id)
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
            remove_cancel()
            self.agent.close(session.id)
            with self._lock:
                self._active.pop(session.id, None)

    def _chunk(self, ctx, index, start, end, context_start, reads, *, records=None):
        if records is None:
            records = self._material(ctx, reads)
        if end is None:
            end = max(
                (float(row.get("end") or row.get("start") or 0) for row in records),
                default=0,
            )
        core, context = [], []
        for row in records:
            lo = float(row.get("start") or 0)
            hi = float(row.get("end") or lo)
            if start <= lo < end:
                core.append(row)
            elif lo < start and hi > context_start:
                context.append(row)
        files = {}
        for name, content in (
            (
                "lecture_source.md",
                render(
                    sorted(core + context, key=lambda row: float(row.get("start") or 0))
                ),
            ),
            ("source.md", render(core)),
            ("context.md", render(context)),
        ):
            files[name] = ctx.workspace.path(name)
            files[name].write_text(content, encoding="utf-8")
        readonly = tuple(files)
        for name, header in NOTE_HEADERS.items():
            files[name] = ctx.workspace.path(f"chunks/{index:04d}/{name}")
            files[name].parent.mkdir(parents=True, exist_ok=True)
            files[name].write_text(header, encoding="utf-8")
        ctx.workspace.path(f"chunks/{index:04d}/interval.json").write_text(
            json.dumps({"start": start, "end": end}), encoding="utf-8"
        )
        if core:
            self._run_agent(
                ctx,
                FileWorkspace(files, readonly=readonly),
                "note_chunk",
                self.setting("notes.chunk_system_prompt", CHUNK_SYSTEM) or CHUNK_SYSTEM,
                CHUNK,
            )
            self._validate(files)

    def _final(self, ctx: StepContext, instruction: str | None):
        files = {"lecture_source.md": ctx.workspace.path("lecture_source.md")}
        index = []
        chunk_root = ctx.workspace.path("chunks", phase="prepare")
        for path in sorted(chunk_root.glob("*/*.md")):
            logical = "chunks/" + path.relative_to(chunk_root).as_posix()
            files[logical] = path
            index.append(logical)
        files["index.md"] = ctx.workspace.path("index.md")
        files["index.md"].write_text("\n".join(index), encoding="utf-8")
        readonly = tuple(files)
        for name, header in NOTE_HEADERS.items():
            files[name] = ctx.workspace.path(name)
            if not files[name].is_file():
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
                "sources": ["lecture_source.md"],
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
            "lecture_source.md"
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
        with self._live_condition:
            self._live_condition.notify_all()
        for session in sessions:
            self.agent.cancel(session)
