from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.core.metrics import TokenUsage
from app.review.proposal import ReviewProposal
from evals.review.cases import CaseSetName

REPORTS_DIR = Path(__file__).resolve().parents[1] / "reports"

AgentPlacement = Literal["in-process", "agentcore"]


class CaseResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    proposal: ReviewProposal | None
    retrieved_clauses: list[str] | None  # None when there is no proposal
    failure: str | None
    usage: TokenUsage | None = None  # None in runs that didn't record it


class RunResults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    started_at: datetime
    model: str
    case_set: CaseSetName = "dev"
    agent_placement: AgentPlacement = "in-process"
    prompt_cache: bool = True
    cases: list[CaseResult]


def save_results(results: RunResults, path: Path) -> None:
    path.write_text(results.model_dump_json(indent=2) + "\n", "utf-8")


def load_results(path: Path) -> RunResults:
    return RunResults.model_validate_json(path.read_text("utf-8"))


def latest_results(case_set: CaseSetName, reports_dir: Path = REPORTS_DIR) -> Path | None:
    """The set's in-process run that started last, whatever its file is called (e.g.
    review-baseline.json); AgentCore runs, rechecks of some cases and runs without prompt caching
    are compared against it, not with it"""
    size_and_start: dict[Path, tuple[int, datetime]] = {}
    for path in reports_dir.glob("review-*.json"):
        run = load_results(path)
        if run.case_set == case_set and run.agent_placement == "in-process" and run.prompt_cache:
            # a recheck has fewer cases; not compared with the cases file, which grows over time
            size_and_start[path] = (len(run.cases), run.started_at)
    return max(size_and_start, key=size_and_start.__getitem__, default=None)
