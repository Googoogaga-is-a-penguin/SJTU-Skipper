from __future__ import annotations

import posixpath
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TaskState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"


class PoolDefinition(BaseModel):
    id: str
    title: str
    default_limit: int
    owner: str


class PhaseKey(BaseModel):
    model_config = ConfigDict(frozen=True)
    class_id: str
    phase: str


class FileSpec(BaseModel):
    phase: str
    path: str

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        if not value or value.startswith("/"):
            raise ValueError("path must be a non-empty relative POSIX path")
        normalized = posixpath.normpath(value)
        if normalized == "." or normalized == ".." or normalized.startswith("../"):
            raise ValueError("path must remain inside its root")
        return normalized


@dataclass
class StepContext:
    class_id: str
    phase: str
    step_id: str
    group_id: str
    workspace: Any
    channel: Any
    cancel_event: threading.Event
    runtime: Any = None

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()


@dataclass
class StepSpec:
    id: str
    runner: Callable[[StepContext], None]
    reads: tuple[FileSpec, ...] = ()
    writes: tuple[str, ...] = ()
    quota_fn: Callable[[StepContext], Mapping[str, int]] | None = None
    title: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.writes = tuple(FileSpec(phase="", path=path).path for path in self.writes)


@dataclass
class StepGroupSpec:
    id: str
    steps: tuple[StepSpec, ...]
    depends_on: tuple[str, ...] = ()


class StepRecord(BaseModel):
    id: str
    state: TaskState = TaskState.PENDING
    reads: list[FileSpec] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    quota: dict[str, int] = Field(default_factory=dict)
    error: str | None = None
    agent_session_id: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)


class StepGroupRecord(BaseModel):
    id: str
    depends_on: list[str] = Field(default_factory=list)
    state: TaskState = TaskState.PENDING
    steps: list[StepRecord] = Field(default_factory=list)


class PhaseRecord(BaseModel):
    class_id: str
    phase: str
    depends_on: list[str] = Field(default_factory=list)
    state: TaskState = TaskState.PENDING
    groups: list[StepGroupRecord] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class SchedulerStateSnapshot(BaseModel):
    pools: list[dict[str, Any]] = Field(default_factory=list)
    phase_order: list[PhaseKey] = Field(default_factory=list)
    phases: list[PhaseRecord] = Field(default_factory=list)
