# SJTU-Skipper Terminology

Use these exact terms across code, prompts, logs, UI copy, and documentation.

| Term             | Meaning                                                                                                                          |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| `Class`          | A single lecture or manual media item identified by `class_id`. Stored under `data_dir/classes/<class_id>/`.                     |
| `Phase`          | A named stage for a class (`prepare`, `note`, or `ask`), identified by `(class_id, phase)`.                                      |
| `StepGroup`      | A DAG node inside a Phase. All member `Step` items start atomically when predecessor groups are `COMPLETED` and pool quotas fit. |
| `Step`           | An atomic execution unit inside a `StepGroup` with declared `reads`, `writes`, `quota_fn`, and `runner`.                         |
| `Pool`           | A named concurrency/admission quota pool registered by a plugin (for example `download`, `ffmpeg`, `stt`, `llm`).                |
| `PhaseWorkspace` | Permanent output directory for `(class_id, phase)` at `data_dir/classes/<class_id>/phases/<phase>/`.                             |
| `StepWorkspace`  | Temporary per-step working directory under `data_dir/tmp/` using `FICLONE` reflink copy-on-write and atomic commit.              |
| `GroupChannel`   | Thread-safe bounded channel set (`BoundedChannel`) connecting coupled real-time `Step` runners inside one `StepGroup`.           |
| `Draft`          | An in-progress file inside a running `StepWorkspace`, readable via `read_draft` or `/api/files/...?step_id=...`.                 |
| `QA Tree`        | Structured question-and-answer records stored in `phases/ask/qa.json` with `parent_qa_id` and text anchor fields.                |
