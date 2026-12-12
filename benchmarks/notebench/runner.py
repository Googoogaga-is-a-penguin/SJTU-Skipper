"""Case loader, evaluation orchestrator, and CLI runner for Skipper-NoteBench."""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path

from .judges import JudgeClient, evaluate_l1, evaluate_l2_pairwise
from .l0_static import evaluate_l0
from .schema import (
    CaseEvaluationResult,
    GroundTruthChecklist,
    NoteBenchCase,
    NoteTriplet,
)

CASES_DIR = Path(__file__).with_name("cases")


def _read_triplet(directory: Path) -> NoteTriplet | None:
    if not directory.is_dir():
        return None
    k = directory / "note_knowledge.md"
    g = directory / "note_gossip.md"
    n = directory / "note_notice.md"
    if not k.is_file():
        return None
    return NoteTriplet(
        knowledge=k.read_text(encoding="utf-8"),
        gossip=g.read_text(encoding="utf-8")
        if g.is_file()
        else "# 完整笔记：闲话与分享\n",
        notice=n.read_text(encoding="utf-8") if n.is_file() else "# 完整笔记：通知\n",
    )


def load_case(case_dir: Path) -> NoteBenchCase:
    meta = json.loads((case_dir / "case.json").read_text(encoding="utf-8"))
    source = (case_dir / "lecture_source.md").read_text(encoding="utf-8")
    checklist = GroundTruthChecklist.from_dict(
        json.loads((case_dir / "checklist.json").read_text(encoding="utf-8"))
    )
    learning_path = case_dir / "mock_learning.json"
    mock_learning = (
        tuple(json.loads(learning_path.read_text(encoding="utf-8")))
        if learning_path.is_file()
        else ()
    )
    baseline = _read_triplet(case_dir / "baseline")
    return NoteBenchCase(
        case_id=str(meta["case_id"]),
        course_name=str(meta["course_name"]),
        lecture_source=source,
        checklist=checklist,
        mock_learning=mock_learning,
        supplement_level=str(meta.get("supplement_level", "none")),
        generation_mode=str(meta.get("generation_mode", "default")),
        baseline=baseline,
    )


def load_builtin_cases() -> list[NoteBenchCase]:
    if not CASES_DIR.is_dir():
        return []
    return [
        load_case(path)
        for path in sorted(CASES_DIR.iterdir())
        if path.is_dir() and (path / "case.json").is_file()
    ]


def evaluate_case(
    case: NoteBenchCase,
    candidate: NoteTriplet,
    *,
    complete_fn: Callable[[list[dict[str, str]]], str] | None = None,
    run_arena: bool = True,
) -> CaseEvaluationResult:
    """Run L0 static gate + optional L1 AKU judge + optional L2 arena judge."""
    l0 = evaluate_l0(candidate, supplement_level=case.supplement_level)
    l1 = evaluate_l1(case, candidate, complete_fn) if complete_fn is not None else None
    l2 = (
        evaluate_l2_pairwise(case, candidate, case.baseline, complete_fn)
        if complete_fn is not None and run_arena and case.baseline is not None
        else None
    )

    if l1 is None:
        overall = l0.score
    elif l2 is None:
        overall = 0.30 * l0.score + 0.70 * l1.score
    else:
        arena_bonus = (
            1.0 if l2.winner == "candidate" else (0.5 if l2.winner == "tie" else 0.0)
        )
        overall = 0.25 * l0.score + 0.60 * l1.score + 0.15 * arena_bonus

    return CaseEvaluationResult(
        case_id=case.case_id,
        overall_score=round(overall, 4),
        l0=l0,
        l1=l1,
        l2=l2,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Skipper-NoteBench evaluation.")
    parser.add_argument("--case", default="", help="Specific case_id to evaluate")
    parser.add_argument(
        "--notes-dir",
        type=Path,
        default=None,
        help="Directory containing candidate note_knowledge.md / note_gossip.md / note_notice.md",
    )
    parser.add_argument(
        "--base-url", default="", help="OpenAI-compatible Judge base URL"
    )
    parser.add_argument("--api-key", default="", help="Judge API key")
    parser.add_argument("--model", default="deepseek-chat", help="Judge model ID")
    args = parser.parse_args(argv)

    cases = load_builtin_cases()
    if args.case:
        cases = [c for c in cases if c.case_id == args.case]
    if not cases:
        raise SystemExit("No benchmark cases found.")

    judge = (
        JudgeClient(base_url=args.base_url, api_key=args.api_key, model=args.model)
        if args.base_url and args.api_key
        else None
    )
    try:
        reports = []
        for case in cases:
            candidate = (
                _read_triplet(args.notes_dir)
                if args.notes_dir is not None
                else case.baseline
            )
            if candidate is None:
                continue
            res = evaluate_case(
                case,
                candidate,
                complete_fn=judge.complete if judge is not None else None,
            )
            reports.append(res.to_dict())
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    finally:
        if judge is not None:
            judge.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
