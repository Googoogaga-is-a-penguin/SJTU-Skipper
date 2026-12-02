from __future__ import annotations

from types import SimpleNamespace

from plugins.llm_core.ledger import (
    CostLedger,
    format_cost,
    normalise_usage,
    part_label,
    usage_cost,
)
from plugins.llm_core.plugin import LLMPlugin


def test_normalise_usage_accepts_pi_ai_and_openai_shapes():
    assert normalise_usage({"input": 1000, "cacheRead": 400, "output": 200}) == {
        "input": 1000,
        "cache_read": 400,
        "cache_miss": 600,
        "output": 200,
    }
    assert normalise_usage(
        {"prompt_tokens": 1000, "completion_tokens": 200, "prompt_cache_hit_tokens": 400}
    ) == {
        "input": 1000,
        "cache_read": 400,
        "cache_miss": 600,
        "output": 200,
    }


def test_normalise_usage_keeps_miss_tokens_without_input_total():
    usage = normalise_usage({"cache_miss_tokens": 500, "output_tokens": 100})
    assert usage["cache_miss"] == 500
    assert usage["output"] == 100


def test_usage_cost_reads_runtime_reported_total():
    assert usage_cost({"cost": {"total": 0.25}}) == 0.25
    assert usage_cost({"cost": 0.5}) == 0.5
    assert usage_cost({}) == 0.0
    assert usage_cost({"cost": {"input": 1, "output": 2}}) == 0.0


def test_ledger_records_reported_cost_and_zero_when_missing(tmp_path):
    ledger = CostLedger(tmp_path)
    ledger.record(
        "class-1", "vlm", usage={"input": 1000, "output": 100, "cost": {"total": 0.02}}
    )
    ledger.record("class-1", "note_chunk", usage={"input": 2000, "output": 200})
    summary = ledger.summary("class-1")
    assert summary["parts"]["vlm"]["cost"] == 0.02
    assert summary["parts"]["note_chunk"]["cost"] == 0.0
    assert summary["totals"]["cost"] == 0.02
    assert summary["totals"]["calls"] == 2
    assert summary["totals"]["input"] == 3000


def test_ledger_persists_across_instances(tmp_path):
    CostLedger(tmp_path).record(
        "class-2", "notes_writer", usage={"input": 500_000, "cost": {"total": 1.5}}
    )
    reopened = CostLedger(tmp_path)
    summary = reopened.summary("class-2")
    assert summary["totals"]["cost"] == 1.5
    assert [row["scope"] for row in reopened.scopes()] == ["class-2"]


def test_ledger_sanitises_scope_names(tmp_path):
    ledger = CostLedger(tmp_path)
    ledger.record("../evil/name", "vlm", usage={"input": 1})
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert ".." not in files[0].name
    assert ledger.scopes()[0]["scope"] == "../evil/name"


def test_part_labels_and_format():
    assert part_label("teaching_tutor") == "教学对话"
    assert part_label("unknown_part") == "unknown_part"
    assert format_cost(0) == "0"
    assert format_cost(0.5) == "0.500"
    assert format_cost(3) == "3.00"


def test_cost_page_renders_class_and_part_rows(tmp_path):
    ledger = CostLedger(tmp_path)
    ledger.record(
        "class-x", "vlm", usage={"input": 1000, "output": 100, "cost": {"total": 2.0}}
    )
    ledger.record(
        "class-x",
        "teaching_tutor",
        usage={"input": 500, "output": 50, "cost": {"total": 1.0}},
    )
    plugin = LLMPlugin()
    plugin.ledger = ledger
    plugin._ctx = SimpleNamespace(data_dir=tmp_path)
    blocks = plugin._render_cost_page()
    text = str(blocks)
    assert "计费" in text
    assert "板书识别" in text
    assert "教学对话" in text
    assert "2.00" in text
    assert "1.00" in text
