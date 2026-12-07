"""Skipper-NoteBench: 3-tier deterministic + LLM-as-a-Judge note evaluation benchmark."""

from .judges import JudgeClient, evaluate_l1, evaluate_l2_pairwise
from .l0_static import evaluate_l0
from .runner import evaluate_case, load_builtin_cases, load_case
from .schema import (
    CaseEvaluationResult,
    GroundTruthChecklist,
    L0Report,
    L1Report,
    L2ArenaReport,
    NoteBenchCase,
    NoteTriplet,
)

__all__ = [
    "CaseEvaluationResult",
    "GroundTruthChecklist",
    "JudgeClient",
    "L0Report",
    "L1Report",
    "L2ArenaReport",
    "NoteBenchCase",
    "NoteTriplet",
    "evaluate_case",
    "evaluate_l0",
    "evaluate_l1",
    "evaluate_l2_pairwise",
    "load_builtin_cases",
    "load_case",
]
