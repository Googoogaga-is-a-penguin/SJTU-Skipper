# SJTU-Skipper Architecture

## System Overview

SJTU-Skipper separates a Python FastAPI backend from a Vue 3 TypeScript frontend.
The backend owns media ingestion, speech-to-text (STT), vision-language recognition (VLM), note generation, question answering, and task scheduling.
The frontend renders the workspace in the browser and communicates with the backend through JSON REST endpoints, binary media/file streams, and a WebSocket event stream.

```
Vue 3 + TypeScript Frontend (src/frontend/ -> src/ui/static/dist/)
    |  JSON REST + WebSocket (/ws) + Binary Streams (/api/media, /api/files)
    v
FastAPI Server (src/ui/server.py, src/ui/schemas.py)
    |
    v
Runtime + PluginManager + ServiceRegistry + EventBus + SchedulerEngine (src/core/)
    |
    v
Builtin and External Plugins (src/plugins/)
```

## Core Scheduler Engine

`SchedulerEngine` (`src/core/scheduler/engine.py`) executes all asynchronous work as a persisted directed acyclic graph (DAG).

### Hierarchy

1. **Phase**: Identified by `(class_id, phase)` where `phase` is `prepare`, `note`, or `ask`.
   A Phase can declare `depends_on` predecessor phases for the same `class_id`.
2. **StepGroup**: A DAG node inside a Phase. All `StepGroup` and `Step` items are created together when the Phase is created. Dynamic append during execution is not permitted.
   A `StepGroup` starts only when all predecessor `StepGroup` items are `COMPLETED` and the sum of its member `Step` quotas fits all registered `Pool` limits.
3. **Step**: An atomic unit of work inside a `StepGroup` with declared `reads`, `writes`, `quota_fn`, and `runner`.

### Strict Phase Ordering

`phase_order` stores the strict sequence of active Phases.
If Phase A precedes Phase B in `phase_order`, the scheduler fills available pool quotas with runnable `StepGroup` items from Phase A before examining Phase B.
Users can reorder active Phases via `POST /api/scheduler/phases/reorder`.

### Coupled Real-Time Tasks

Coupled streaming tasks (such as `[live_input, live_stt, live_vlm]`) belong to one `StepGroup` and start together.
They exchange bounded messages through `GroupChannel` (`src/core/scheduler/channel.py`), which provides `BoundedChannel.put`, `BoundedChannel.get`, `close`, and `close_all`.

### Two-Layer Workspaces

- **PhaseWorkspace** (`data_dir/classes/<class_id>/phases/<phase>/`): Permanent shared output directory for a `(class_id, phase)` pair.
- **StepWorkspace** (`data_dir/tmp/<class_id>/<phase>/<step_id>-<uuid>/`): Temporary per-step directory created when a `Step` starts.
  - Declared `reads` are cloned into the temporary directory via Linux `FICLONE` reflink (`0x40049409`) when supported, or copied otherwise.
  - Read-only cross-phase inputs use `0o444` permissions.
  - Declared `writes` are atomically moved back into `PhaseWorkspace` on completion.
  - The temporary directory is deleted when the `Step` exits.
  - While `RUNNING`, `read_draft` exposes in-progress files for live preview.

### Cancel, Recovery, and Output Cleanup

- Starting or restarting a Phase does not clear `PhaseWorkspace`.
- Clearing outputs is an explicit operation (`DELETE /api/scheduler/classes/{class_id}/phases/{phase}/output`) that cascades to downstream dependent Phases and returns `409` if any target or downstream Phase is active.
- `cancel_phase(class_id, phase)` triggers cancellation events, closes `GroupChannel`, terminates child processes, deletes temporary workspaces, and marks the Phase `COMPLETED` while preserving committed outputs.
- On startup, `SchedulerEngine.start()` resets leftover `RUNNING` tasks in `scheduler_state.json` to `PENDING`, removes `data_dir/tmp/`, and resumes scheduling.

## Recording DAG Construction

For recorded classes, the `prepare` Phase partitions `[0, T)` by independent stage widths (`prepare.download_chunk_seconds=120`, `stt.chunk_seconds=30`, `vlm.chunk_seconds=60`, `notes.chunk_seconds=600`, `notes.overlap_seconds=60`).
Dependencies between `download_<i>`, `stt_<j>`, `vlm_<m>`, and `chunk_note_<k>` follow exact half-open interval intersection:
`a.start < b.end and b.start < a.end`.

## Frontend Architecture

- Source lives in `src/frontend/` and builds via `bun run build:ui` (`@vue/compiler-sfc` + `Bun.build`) into `src/ui/static/dist/`.
- Styling uses `modern-normalize` and semantic scoped component CSS with `light-dark(...)` tokens in `src/frontend/src/styles/tokens.css`.
- `src/frontend/src/core/pluginRegistry.ts` mounts frontend plugin modules 1:1 with the `plugins` list returned by `GET /api/bootstrap`.
