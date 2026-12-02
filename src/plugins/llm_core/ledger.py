"""Per-class usage and cost accounting.

Money is never derived here: the runtime prices each call from the model's
configured ``cost`` rates and reports the result in ``usage.cost``. This
ledger only accumulates what the runtime reported, so a model whose rates are
left empty simply records 0.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Mapping

#: Display labels for the parts that can spend tokens.
PART_LABELS = {
    "vlm": "板书识别",
    "note_chunk": "分段笔记",
    "note_writer": "完整笔记",
    "note_review": "笔记审阅",
    "teaching_plan": "教案与学情",
    "teaching_tutor": "教学对话",
    "teaching_assess": "判卷",
    "teaching_review": "教案审阅",
    "ask_instant": "快速问答",
    "ask_research": "研究问答",
    "other": "其他",
}

MAX_ENTRIES = 2000
_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def part_label(part: str) -> str:
    return PART_LABELS.get(str(part), str(part) or "其他")


def normalise_usage(usage: Mapping[str, Any] | None) -> dict[str, int]:
    """Accept pi-ai camelCase, DeepSeek snake_case, and OpenAI usage dicts."""

    usage = usage or {}
    details = usage.get("prompt_tokens_details") or {}
    input_tokens = int(
        usage.get("input")
        or usage.get("input_tokens")
        or usage.get("prompt_tokens")
        or 0
    )
    output_tokens = int(
        usage.get("output")
        or usage.get("output_tokens")
        or usage.get("completion_tokens")
        or 0
    )
    cache_read = int(
        usage.get("cacheRead")
        or usage.get("cache_read")
        or usage.get("cache_read_tokens")
        or usage.get("prompt_cache_hit_tokens")
        or (details.get("cached_tokens") if isinstance(details, Mapping) else 0)
        or 0
    )
    cache_read = min(cache_read, input_tokens) if input_tokens else cache_read
    miss = max(0, input_tokens - cache_read)
    if not miss and usage.get("cache_miss_tokens"):
        miss = int(usage["cache_miss_tokens"])
    return {
        "input": input_tokens,
        "cache_read": cache_read,
        "cache_miss": miss,
        "output": output_tokens,
    }


def usage_cost(usage: Mapping[str, Any] | None) -> float:
    """Read the runtime-reported cost from a usage dict."""

    usage = usage or {}
    cost = usage.get("cost")
    if isinstance(cost, (int, float)):
        return float(cost)
    if isinstance(cost, Mapping):
        try:
            return float(cost.get("total") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    try:
        return float(usage.get("cost_total") or usage.get("total_cost") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _empty_bucket() -> dict[str, float]:
    return {
        "calls": 0,
        "input": 0,
        "cache_read": 0,
        "cache_miss": 0,
        "output": 0,
        "cost": 0.0,
    }


class CostLedger:
    """Token and cost accounting persisted per scope (a class session id)."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.RLock()
        self._cache: dict[str, dict[str, Any]] = {}

    # -- storage -------------------------------------------------------
    @staticmethod
    def _safe(scope: str) -> str:
        cleaned = _SAFE.sub("_", str(scope or "global")).strip("._-")
        return cleaned or "global"

    def _path(self, scope: str) -> Path:
        return self.root / f"{self._safe(scope)}.json"

    def _load(self, scope: str) -> dict[str, Any]:
        with self._lock:
            cached = self._cache.get(scope)
            if cached is not None:
                return cached
            path = self._path(scope)
            try:
                data = json.loads(path.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                data = {}
            if not isinstance(data, dict):
                data = {}
            data.setdefault("scope", scope)
            data.setdefault("parts", {})
            data.setdefault("entries", [])
            self._cache[scope] = data
            return data

    def _flush(self, scope: str, data: dict[str, Any]) -> None:
        path = self._path(scope)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8"
            )
            temp.replace(path)
        except OSError:
            # Accounting must never break the feature that incurred the cost.
            pass

    # -- recording -----------------------------------------------------
    def record(
        self,
        scope: str,
        part: str,
        *,
        role: str = "",
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        cost: float | None = None,
        at: float | None = None,
    ) -> dict[str, Any]:
        """Add one call's usage and return the updated summary for *scope*."""

        tokens = normalise_usage(usage)
        amount = float(cost) if cost is not None else usage_cost(usage)
        part = str(part or "other")
        moment = time.time() if at is None else float(at)
        with self._lock:
            data = self._load(scope)
            bucket = data["parts"].setdefault(part, _empty_bucket())
            bucket["calls"] += 1
            for key in ("input", "cache_read", "cache_miss", "output"):
                bucket[key] += tokens[key]
            bucket["cost"] = round(float(bucket["cost"]) + amount, 8)
            entries = data["entries"]
            entries.append(
                {
                    "ts": moment,
                    "part": part,
                    "role": role,
                    "model": model,
                    "cost": round(amount, 8),
                    **tokens,
                }
            )
            if len(entries) > MAX_ENTRIES:
                del entries[: len(entries) - MAX_ENTRIES]
            data["updated"] = moment
            self._flush(scope, data)
        return self.summary(scope)

    # -- reading -------------------------------------------------------
    def summary(self, scope: str) -> dict[str, Any]:
        with self._lock:
            data = self._load(scope)
            parts = {
                part: dict(bucket)
                for part, bucket in (data.get("parts") or {}).items()
            }
        totals = _empty_bucket()
        for bucket in parts.values():
            totals["calls"] += bucket["calls"]
            for key in ("input", "cache_read", "cache_miss", "output"):
                totals[key] += bucket[key]
            totals["cost"] = round(totals["cost"] + bucket["cost"], 8)
        return {
            "scope": scope,
            "parts": parts,
            "totals": totals,
            "updated": data.get("updated", 0.0),
        }

    def scopes(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """List known scopes, most recently updated first."""

        rows: list[dict[str, Any]] = []
        if not self.root.is_dir():
            return rows
        for path in self.root.glob("*.json"):
            try:
                data = json.loads(path.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            scope = str(data.get("scope") or path.stem)
            rows.append(
                {
                    "scope": scope,
                    "updated": float(data.get("updated") or 0.0),
                    "path": path,
                }
            )
        rows.sort(key=lambda row: row["updated"], reverse=True)
        return rows[:limit]

    def entries(self, scope: str, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            data = self._load(scope)
            return list(data.get("entries") or [])[-limit:]

    def clear(self, scope: str) -> None:
        with self._lock:
            self._cache.pop(scope, None)
            try:
                self._path(scope).unlink()
            except OSError:
                pass


def format_cost(value: float) -> str:
    """Render a cost amount with a sensible number of decimals."""

    if value <= 0:
        return "0"
    if value >= 1:
        return f"{value:.2f}"
    if value >= 0.01:
        return f"{value:.3f}"
    return f"{value:.5f}"


__all__ = [
    "CostLedger",
    "PART_LABELS",
    "format_cost",
    "normalise_usage",
    "part_label",
    "usage_cost",
]
