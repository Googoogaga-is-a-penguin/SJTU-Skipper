from __future__ import annotations

import errno
import fcntl
import os
import shutil
import uuid
from pathlib import Path
from typing import Self

from core.file_access import path_lock

from .models import FileSpec

FICLONE = 0x40049409


def normalize_rel_path(path: str) -> str:
    if not path or path.startswith("/"):
        raise ValueError("path must be a non-empty relative POSIX path")
    normalized = os.path.normpath(path).replace(os.sep, "/")
    if normalized in (".", "..") or normalized.startswith("../"):
        raise ValueError("path must remain inside its root")
    return normalized


class PhaseWorkspace:
    def __init__(self, data_dir: Path, class_id: str, phase: str) -> None:
        self.workspace_dir = data_dir / "classes" / class_id / "phases" / phase

    def resolve(self, rel_path: str) -> Path:
        return self.workspace_dir / normalize_rel_path(rel_path)

    def clear(self) -> None:
        if self.workspace_dir.exists():
            for child in self.workspace_dir.iterdir():
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)

    def list_files(self) -> list[str]:
        if not self.workspace_dir.exists():
            return []
        return sorted(
            path.relative_to(self.workspace_dir).as_posix()
            for path in self.workspace_dir.rglob("*")
            if path.is_file()
        )


class StepWorkspace:
    def __init__(
        self,
        data_dir: Path,
        class_id: str,
        phase: str,
        step_id: str,
        reads: tuple[FileSpec, ...] = (),
    ) -> None:
        self.data_dir = data_dir
        self.class_id = class_id
        self.phase = phase
        self.reads = reads
        self.tmp_dir = (
            data_dir / "tmp" / class_id / phase / f"{step_id}-{uuid.uuid4().hex[:8]}"
        )
        self.phase_dir = data_dir / "classes" / class_id / "phases" / phase

    def __enter__(self) -> Self:
        return self.prepare()

    def prepare(self) -> StepWorkspace:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        for spec in self.reads:
            src = (
                self.data_dir
                / "classes"
                / self.class_id
                / "phases"
                / spec.phase
                / spec.path
            )
            dst = (
                self.tmp_dir / spec.path
                if spec.phase == self.phase
                else self.tmp_dir / "_deps" / spec.phase / spec.path
            )
            if src.is_file():
                self._clone_file(src, dst)
                if spec.phase != self.phase:
                    dst.chmod(0o444)
        return self

    def path(self, rel_path: str, *, phase: str | None = None) -> Path:
        rel = normalize_rel_path(rel_path)
        return (
            self.tmp_dir / rel
            if phase is None or phase == self.phase
            else self.tmp_dir / "_deps" / normalize_rel_path(phase) / rel
        )

    def read_path(self, spec: FileSpec) -> Path:
        return self.path(spec.path, phase=spec.phase)

    @staticmethod
    def _clone_file(src: Path, dst: Path) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            with src.open("rb") as source, dst.open("wb") as target:
                fcntl.ioctl(target.fileno(), FICLONE, source.fileno())
        except OSError as exc:
            if dst.exists():
                dst.unlink()
            if exc.errno not in (
                errno.EOPNOTSUPP,
                errno.EXDEV,
                errno.EINVAL,
                errno.ENOTTY,
                errno.ENOSYS,
                errno.EPERM,
            ):
                raise
            shutil.copyfile(src, dst)
            shutil.copystat(src, dst)

    def commit(self, writes: tuple[str, ...]) -> None:
        for rel_path in writes:
            source = self.path(rel_path)
            if not source.is_file():
                continue
            target = self.phase_dir / normalize_rel_path(rel_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            with path_lock(target):
                temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                shutil.copy2(source, temp)
                os.replace(temp, target)

    def read_draft(self, rel_path: str) -> bytes | None:
        path = self.path(rel_path)
        return path.read_bytes() if path.is_file() else None

    def cleanup(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def __exit__(self, *_: object) -> None:
        self.cleanup()
