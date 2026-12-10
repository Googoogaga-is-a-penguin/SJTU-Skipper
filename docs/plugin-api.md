# SJTU-Skipper Plugin and HTTP API

## Backend Plugin Contract

Every plugin subclasses `Plugin` (`src/core/plugin.py`), declares `id`, `requires`, `optional_requires`, and `provides`, and implements `setup(ctx: PluginContext)` and `teardown(ctx: PluginContext)`.

### PluginContext

`PluginContext` provides:

- `plugin_id`: Unique plugin identifier.
- `data_dir`: Root data directory (`data_dir/classes/<class_id>/phases/<phase>/`).
- `events`: Scoped `EventBus` for publishing and subscribing to domain events.
- `llm`: `LLMProxy` for role registration and OMP runtime calls.
- `services`: Scoped `ServiceRegistry` for publishing and calling narrow service facades.
- `meta`: Scoped `MetaRegistry` for prompt metadata providers.
- `scheduler`: `SchedulerEngine` for registering pools and creating or cancelling Phases.
- `class_dir(class_id)` and `phase_dir(class_id, phase)`: Workspace path helpers.

### Dynamic Pool Registration

Plugins register quota pools via:

```python
ctx.scheduler.register_pool(owner, pool_id, title, default_limit=8)
```

`PluginManager.unload` removes pools owned by an unloaded plugin via `scheduler.unregister_pools(plugin_id)`.
Registered pools automatically appear under settings as `pool.<pool_id>` integer controls.

## HTTP and WebSocket Endpoints

### System and Scheduler

- `GET /api/health` -> `{"ok": true, "started": bool}`
- `GET /api/bootstrap` -> `BootstrapResponse` (`plugins`, `commands`, `pools`, `classes`, `scheduler`, `settings`)
- `GET /api/scheduler/state` -> `SchedulerState`
- `POST /api/scheduler/phases/reorder` -> `SchedulerState`
- `POST /api/scheduler/phases/{class_id}/{phase}/cancel` -> `PhaseDetail`
- `DELETE /api/scheduler/classes/{class_id}/phases/{phase}/output` -> `{"ok": true}` (`409` when active)

### Input, Notes, Reader, and Ask

- `GET /api/input/tree`, `POST /api/input/refresh`, `POST /api/input/classes/{class_id}/start`, `POST /api/input/manual`
- `GET /api/reader/documents/{class_id}`, `GET /api/reader/content`
- `POST /api/notes/{class_id}/generate`
- `POST /api/ask/{class_id}`, `POST /api/ask/{class_id}/{qa_id}/collapse`, `DELETE /api/ask/{class_id}/{qa_id}`

### Diagnostics, Settings, LLM, Learning, Preferences, Agent

- `GET /api/stt/{class_id}`, `GET /api/vlm/{class_id}`
- `GET /api/settings`, `PUT /api/settings`
- `GET /api/llm/catalog`, `POST /api/llm/providers`, `DELETE /api/llm/providers/{provider_id}`, `POST /api/llm/discover`, `PUT /api/llm/models`, `PUT /api/llm/roles`, `POST /api/llm/credentials`, `POST /api/llm/opencode/login`, `DELETE /api/llm/opencode/login`
- `GET /api/learning`, `POST /api/learning`, `DELETE /api/learning/{record_id}`, `POST /api/learning/rebuild`
- `GET /api/preferences`, `POST /api/preferences`, `POST /api/preferences/{pref_id}/resolve`, `DELETE /api/preferences/{pref_id}`
- `GET /api/agent/logs/{class_id}/{phase}/{step_id}`, `POST /api/agent/logs/{class_id}/{phase}/{step_id}/message`

### Binary Streams and WebSocket

- `GET, HEAD /api/media?src=...`: Proxies allowed SJTU media streams with `Range` support.
- `GET /api/files/{class_id}/{phase}/{subpath}`: Serves Phase workspace files (or active `StepWorkspace` draft files when `step_id` is supplied).
- `WS /ws`: Pushes JSON events (`scheduler.updated`, `agent.log.updated`, `reader.updated`, `stt.updated`, `vlm.updated`, `settings.updated`, `toast`).

## Frontend Plugin Contract

Frontend plugins live in `src/frontend/src/plugins/<id>/` and implement `FrontendPlugin`:

- `id`: Matches the backend plugin `id` 1:1.
- `setup(ctx: FrontendPluginContext)`: Registers sidebar tabs (`registerTab`), center pages (`registerPage`), command palette entries (`registerCommand`), reader selection actions (`registerSelectionAction`), and settings sections (`registerSettingsSection`).
