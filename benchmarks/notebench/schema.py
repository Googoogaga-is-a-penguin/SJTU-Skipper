"""Data schemas for Skipper-NoteBench cases and L0/L1/L2 evaluation reports."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class NoteTriplet:
    knowledge: str
    gossip: str
    notice: str

    def files(self) -> dict[str, str]:
        return {
            "note_knowledge.md": self.knowledge,
            "note_gossip.md": self.gossip,
            "note_notice.md": self.notice,
        }


@dataclass(frozen=True, slots=True)
class CoreAKU:
    id: str
    title: str
    must_cover: str
    required_conditions: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CorruptedRepair:
    id: str
    raw_artifact: str
    expected_fix: str


@dataclass(frozen=True, slots=True)
class GroundTruthChecklist:
    core_units: tuple[CoreAKU, ...]
    corrupted_repairs: tuple[CorruptedRepair, ...] = ()
    notices: tuple[str, ...] = ()
    gossip_topics: tuple[str, ...] = ()
    proficient_topics: tuple[str, ...] = ()
    unfamiliar_topics: tuple[str, ...] = ()

    @staticmethod
    def from_dict(raw: dict[str, Any]) -> GroundTruthChecklist:
        units = tuple(
            CoreAKU(
                id=str(item["id"]),
                title=str(item["title"]),
                must_cover=str(item["must_cover"]),
                required_conditions=tuple(item.get("required_conditions", ())),
            )
            for item in raw.get("core_units", ())
        )
        repairs = tuple(
            CorruptedRepair(
                id=str(item["id"]),
                raw_artifact=str(item["raw_artifact"]),
                expected_fix=str(item["expected_fix"]),
            )
            for item in raw.get("corrupted_repairs", ())
        )
        return GroundTruthChecklist(
            core_units=units,
            corrupted_repairs=repairs,
            notices=tuple(str(x) for x in raw.get("notices", ())),
            gossip_topics=tuple(str(x) for x in raw.get("gossip_topics", ())),
            proficient_topics=tuple(str(x) for x in raw.get("proficient_topics", ())),
            unfamiliar_topics=tuple(str(x) for x in raw.get("unfamiliar_topics", ())),
        )


@dataclass(frozen=True, slots=True)
class NoteBenchCase:
    case_id: str
    course_name: str
    lecture_source: str
    checklist: GroundTruthChecklist
    mock_learning: tuple[dict[str, str], ...] = ()
    supplement_level: str = "none"
    generation_mode: str = "default"
    baseline: NoteTriplet | None = None


@dataclass(frozen=True, slots=True)
class L0Report:
    passed: bool
    score: float
    stc_errors: int
    stc_warnings: int
    violations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class L1Report:
    score: float
    aku_recall: float
    condition_fidelity: float
    faithfulness: float
    repair_accuracy: float
    notice_and_routing: float
    learning_adaptation: float
    aku_details: tuple[dict[str, Any], ...] = ()
    hallucinations: tuple[str, ...] = ()
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class L2ArenaReport:
    winner: str  # "candidate" | "baseline" | "tie"
    position_consistent: bool
    forward_winner: str  # when candidate=A, baseline=B
    swapped_winner: str  # when baseline=A, candidate=B
    dimension_winners: dict[str, str] = field(default_factory=dict)
    rationale: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CaseEvaluationResult:
    case_id: str
    overall_score: float
    l0: L0Report
    l1: L1Report | None = None
    l2: L2ArenaReport | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "overall_score": round(self.overall_score, 4),
            "l0": self.l0.to_dict(),
            "l1": self.l1.to_dict() if self.l1 is not None else None,
            "l2": self.l2.to_dict() if self.l2 is not None else None,
        }
