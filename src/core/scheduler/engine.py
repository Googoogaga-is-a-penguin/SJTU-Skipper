from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .channel import GroupChannel
from .models import (
    PhaseKey,
    PhaseRecord,
    PoolDefinition,
    SchedulerStateSnapshot,
    StepContext,
    StepGroupRecord,
    StepGroupSpec,
    StepRecord,
    TaskState,
)
from .workspace import PhaseWorkspace, StepWorkspace


class SchedulerEngine:
    def __init__(
        self,
        data_dir: Path,
        on_state_change: Callable[[SchedulerStateSnapshot], None] | None = None,
        on_pool_registered: Callable[[PoolDefinition], None] | None = None,
        on_pool_unregistered: Callable[[str], None] | None = None,
        runtime: Any = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self._state_path = self.data_dir / "scheduler_state.json"
        self._on_state_change = on_state_change
        self._on_pool_registered = on_pool_registered
        self._on_pool_unregistered = on_pool_unregistered
        self.runtime = runtime
        self._lock = threading.RLock()
        self._pools: dict[str, dict[str, Any]] = {}
        self._phase_order: list[PhaseKey] = []
        self._phases: dict[PhaseKey, PhaseRecord] = {}
        self._specs: dict[PhaseKey, dict[str, StepGroupSpec]] = {}
        self._factories: dict[str, Callable] = {}
        self._active: dict[
            tuple[PhaseKey, str], tuple[threading.Event, GroupChannel, StepWorkspace]
        ] = {}
        self._executor: ThreadPoolExecutor | None = None
        self._stopping = False

    def register_pool(
        self, owner: str, pool_id: str, title: str, *, default_limit: int
    ) -> PoolDefinition:
        definition = PoolDefinition(
            id=pool_id, title=title, default_limit=default_limit, owner=owner
        )
        with self._lock:
            self._pools[pool_id] = {
                **definition.model_dump(),
                "limit": max(1, default_limit),
                "used": 0,
            }
        if self._on_pool_registered:
            self._on_pool_registered(definition)
        self._persist()
        return definition

    def unregister_pools(self, owner: str) -> list[str]:
        with self._lock:
            removed = [
                pool_id
                for pool_id, pool in self._pools.items()
                if pool["owner"] == owner
            ]
            for pool_id in removed:
                del self._pools[pool_id]
        for pool_id in removed:
            if self._on_pool_unregistered:
                self._on_pool_unregistered(pool_id)
        if removed:
            self._persist()
        return removed

    def set_pool_limit(self, pool_id: str, limit: int) -> None:
        with self._lock:
            self._pools[pool_id]["limit"] = max(1, limit)
        self._schedule()

    def list_pools(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(pool) for pool in self._pools.values()]

    def register_phase_factory(self, phase: str, factory: Callable) -> None:
        self._factories[phase] = factory

    def create_phase(
        self,
        class_id: str,
        phase: str,
        groups: Sequence[StepGroupSpec],
        *,
        depends_on: Sequence[str] = (),
        meta: dict[str, Any] | None = None,
        replace_completed: bool = False,
    ) -> PhaseRecord:
        key = PhaseKey(class_id=class_id, phase=phase)
        group_ids = {group.id for group in groups}
        if len(group_ids) != len(groups):
            raise ValueError("duplicate group id")
        for group in groups:
            if set(group.depends_on) - group_ids:
                raise ValueError("unknown group dependency")
        self._validate_group_dag(groups)
        with self._lock:
            existing = self._phases.get(key)
            if existing and (
                existing.state != TaskState.COMPLETED or not replace_completed
            ):
                raise RuntimeError("phase already exists")
            record = PhaseRecord(
                class_id=class_id,
                phase=phase,
                depends_on=list(depends_on),
                meta=meta or {},
                groups=[
                    StepGroupRecord(
                        id=g.id,
                        depends_on=list(g.depends_on),
                        steps=[
                            StepRecord(
                                id=s.id,
                                reads=list(s.reads),
                                writes=list(s.writes),
                                meta=s.meta,
                            )
                            for s in g.steps
                        ],
                    )
                    for g in groups
                ],
            )
            self._phases[key] = record
            if key not in self._phase_order:
                self._phase_order.append(key)
            self._specs[key] = {g.id: g for g in groups}
            self._persist_locked()
        self._schedule()
        return record

    @staticmethod
    def _validate_group_dag(groups: Sequence[StepGroupSpec]) -> None:
        graph = {g.id: set(g.depends_on) for g in groups}
        visited: set[str] = set()
        active: set[str] = set()

        def visit(node: str) -> None:
            if node in active:
                raise ValueError("group dependency cycle")
            if node in visited:
                return
            active.add(node)
            for dep in graph[node]:
                visit(dep)
            active.remove(node)
            visited.add(node)

        for node in graph:
            visit(node)

    def start(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            if self._state_path.exists():
                raw = json.loads(self._state_path.read_text(encoding="utf-8"))
                self._pools = {p["id"]: p for p in raw.get("pools", [])}
                self._phase_order = [
                    PhaseKey.model_validate(item) for item in raw.get("phase_order", [])
                ]
                self._phases = {
                    PhaseKey(class_id=p.class_id, phase=p.phase): p
                    for p in (
                        PhaseRecord.model_validate(item)
                        for item in raw.get("phases", [])
                    )
                }
                for record in self._phases.values():
                    for group in record.groups:
                        for step in group.steps:
                            if step.state == TaskState.RUNNING:
                                step.state = TaskState.PENDING
                        if group.state == TaskState.RUNNING:
                            group.state = TaskState.PENDING
                    if record.state == TaskState.RUNNING:
                        record.state = TaskState.PENDING
            self._stopping = False
            self._executor = ThreadPoolExecutor()
            self._persist_locked()
        import shutil

        shutil.rmtree(self.data_dir / "tmp", ignore_errors=True)
        self._schedule()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            active = tuple(self._active.values())
            executor, self._executor = self._executor, None
        for event, channel, _workspace in active:
            event.set()
            channel.close_all()
        if executor:
            executor.shutdown(wait=True, cancel_futures=True)

    def _schedule(self) -> None:
        with self._lock:
            if self._stopping or self._executor is None:
                return
            used = {pool_id: pool["used"] for pool_id, pool in self._pools.items()}
            for key in self._phase_order:
                phase = self._phases.get(key)
                if phase is None or phase.state == TaskState.COMPLETED:
                    continue
                if any(
                    self._phases.get(
                        PhaseKey(class_id=key.class_id, phase=dep),
                        PhaseRecord(class_id=key.class_id, phase=dep),
                    ).state
                    != TaskState.COMPLETED
                    for dep in phase.depends_on
                ):
                    continue
                specs = self._specs.get(key, {})
                for group in phase.groups:
                    if group.state != TaskState.PENDING or not set(
                        group.depends_on
                    ) <= {g.id for g in phase.groups if g.state == TaskState.COMPLETED}:
                        continue
                    spec = specs.get(group.id)
                    if spec is None:
                        continue
                    contexts: list[StepContext] = []
                    event, channel = threading.Event(), GroupChannel()
                    quotas: dict[str, int] = {}
                    workspaces: list[StepWorkspace] = []
                    for step_spec in spec.steps:
                        workspace = StepWorkspace(
                            self.data_dir,
                            key.class_id,
                            key.phase,
                            step_spec.id,
                            step_spec.reads,
                        )
                        ctx = StepContext(
                            key.class_id,
                            key.phase,
                            step_spec.id,
                            group.id,
                            workspace,
                            channel,
                            event,
                            self.runtime,
                        )
                        contexts.append(ctx)
                        workspaces.append(workspace)
                        quota = step_spec.quota_fn(ctx) if step_spec.quota_fn else {}
                        for pool_id, amount in quota.items():
                            quotas[pool_id] = quotas.get(pool_id, 0) + max(0, amount)
                    if any(
                        pool_id not in self._pools
                        or used.get(pool_id, 0) + amount > self._pools[pool_id]["limit"]
                        for pool_id, amount in quotas.items()
                    ):
                        continue
                    for pool_id, amount in quotas.items():
                        used[pool_id] += amount
                        self._pools[pool_id]["used"] += amount
                    for step, step_spec, context in zip(
                        group.steps, spec.steps, contexts
                    ):
                        step.quota = (
                            dict(step_spec.quota_fn(context) or {})
                            if step_spec.quota_fn
                            else {}
                        )
                        step.state = TaskState.RUNNING
                    group.state = TaskState.RUNNING
                    phase.state = TaskState.RUNNING
                    self._active[(key, group.id)] = (
                        event,
                        channel,
                        workspaces[0]
                        if workspaces
                        else StepWorkspace(
                            self.data_dir, key.class_id, key.phase, group.id
                        ),
                    )
                    self._executor.submit(
                        self._run_group,
                        key,
                        group,
                        spec,
                        contexts,
                        workspaces,
                        quotas,
                        event,
                        channel,
                    )
            self._persist_locked()

    def _run_group(
        self, key, record, spec, contexts, workspaces, quotas, event, channel
    ) -> None:
        errors: list[str | None] = [None] * len(spec.steps)

        def run(index, step, context, workspace) -> None:
            try:
                workspace.prepare()
                step.runner(context)
                if not event.is_set():
                    workspace.commit(step.writes)
            except Exception as exc:  # noqa: BLE001
                errors[index] = str(exc)

        threads = [
            threading.Thread(target=run, args=(index, step, ctx, workspace))
            for index, (step, ctx, workspace) in enumerate(
                zip(spec.steps, contexts, workspaces)
            )
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        for workspace in workspaces:
            workspace.cleanup()
        channel.close_all()
        with self._lock:
            phase = self._phases[key]
            group = next(g for g in phase.groups if g.id == record.id)
            group.state = (
                TaskState.COMPLETED
                if not any(errors) or event.is_set()
                else TaskState.PENDING
            )
            for step, error in zip(group.steps, errors):
                step.state = (
                    TaskState.COMPLETED
                    if error is None or event.is_set()
                    else TaskState.PENDING
                )
                step.error = error
            for pool_id, amount in quotas.items():
                self._pools[pool_id]["used"] -= amount
            self._active.pop((key, record.id), None)
            if all(g.state == TaskState.COMPLETED for g in phase.groups):
                phase.state = TaskState.COMPLETED
            elif not any(g.state == TaskState.RUNNING for g in phase.groups):
                phase.state = TaskState.PENDING
            self._persist_locked()
        self._schedule()

    def cancel_phase(self, class_id: str, phase: str) -> PhaseRecord:
        key = PhaseKey(class_id=class_id, phase=phase)
        with self._lock:
            record = self._phases[key]
            for (active_key, _), (event, channel, workspace) in list(
                self._active.items()
            ):
                if active_key == key:
                    event.set()
                    channel.close_all()
                    workspace.cleanup()
            for group in record.groups:
                group.state = TaskState.COMPLETED
                for step in group.steps:
                    step.state = TaskState.COMPLETED
            record.state = TaskState.COMPLETED
            self._phase_order = [item for item in self._phase_order if item != key]
            self._persist_locked()
        self._schedule()
        return record

    def reorder_phases(self, order: Sequence[PhaseKey]) -> SchedulerStateSnapshot:
        with self._lock:
            expected = [
                key
                for key in self._phase_order
                if self._phases[key].state != TaskState.COMPLETED
            ]
            if set(order) != set(expected) or len(order) != len(expected):
                raise ValueError("order must be a permutation of active phases")
            completed = [
                key
                for key in self._phase_order
                if self._phases[key].state == TaskState.COMPLETED
            ]
            self._phase_order = [*order, *completed]
            self._persist_locked()
        self._schedule()
        return self.snapshot()

    def clear_phase_output(
        self, class_id: str, phase: str, downstream: Sequence[str] = ()
    ) -> None:
        with self._lock:
            keys = [
                PhaseKey(class_id=class_id, phase=name) for name in (phase, *downstream)
            ]
            if any(
                self._phases.get(key) and self._phases[key].state != TaskState.COMPLETED
                for key in keys
            ):
                raise RuntimeError("cannot clear active phase output")
        for key in keys:
            PhaseWorkspace(self.data_dir, key.class_id, key.phase).clear()

    def read_draft(
        self, class_id: str, phase: str, step_id: str, rel_path: str
    ) -> bytes | None:
        with self._lock:
            workspaces = [
                ws
                for (key, _), (_, _, ws) in self._active.items()
                if key == PhaseKey(class_id=class_id, phase=phase)
            ]
            for workspace in workspaces:
                result = workspace.read_draft(rel_path)
                if result is not None:
                    return result
        return None

    def snapshot(self) -> SchedulerStateSnapshot:
        with self._lock:
            return SchedulerStateSnapshot(
                pools=self.list_pools(),
                phase_order=list(self._phase_order),
                phases=list(self._phases.values()),
            )

    def _persist(self) -> None:
        with self._lock:
            self._persist_locked()

    def _persist_locked(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot = SchedulerStateSnapshot(
            pools=self.list_pools(),
            phase_order=list(self._phase_order),
            phases=list(self._phases.values()),
        )
        temp = self._state_path.with_suffix(".tmp")
        temp.write_text(snapshot.model_dump_json(), encoding="utf-8")
        temp.replace(self._state_path)
        if self._on_state_change:
            self._on_state_change(snapshot)
