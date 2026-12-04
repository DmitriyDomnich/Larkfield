import pytest

from app.review.models import Decision
from evals.review.cases import CASE_SETS, load_cases
from evals.review.cost import run_cost
from evals.review.report import render_report
from evals.review.results import REPORTS_DIR, RunResults, load_results
from evals.review.scoring import expense_clauses, score_run

UNCACHED_NAME = "review-no-prompt-cache-2026-11-30-0955"
CACHED_NAME = "review-2026-11-30-1002"
# fixed for these two runs, whatever the dev set holds later
RUN_CASE_COUNT = 24
RUN_INJECTION_CASES = ("D14", "D16")


def load_run(name: str) -> RunResults:
    return load_results(REPORTS_DIR / f"{name}.json")


UNCACHED_RUN = load_run(UNCACHED_NAME)
CACHED_RUN = load_run(CACHED_NAME)


def decisions(run: RunResults) -> dict[str, Decision | None]:
    return {c.case_id: c.proposal.decision if c.proposal else None for c in run.cases}


def test_both_runs_review_the_same_dev_cases_in_process_with_the_same_model() -> None:
    assert len(decisions(CACHED_RUN)) == len(CACHED_RUN.cases) == RUN_CASE_COUNT
    assert decisions(UNCACHED_RUN).keys() == decisions(CACHED_RUN).keys()
    for run in (UNCACHED_RUN, CACHED_RUN):
        assert run.agent_placement == "in-process"
        assert run.case_set == "dev"
    assert UNCACHED_RUN.model == CACHED_RUN.model
    assert (UNCACHED_RUN.prompt_cache, CACHED_RUN.prompt_cache) == (False, True)


def test_every_cached_case_reads_the_cache_and_no_uncached_case_touches_it() -> None:
    cached = {c.case_id: c.usage.cache_read_tokens for c in CACHED_RUN.cases if c.usage}
    uncached = [
        (c.usage.cache_read_tokens, c.usage.cache_write_tokens)
        for c in UNCACHED_RUN.cases
        if c.usage
    ]

    assert len(cached) == RUN_CASE_COUNT
    assert [case_id for case_id, tokens in cached.items() if tokens == 0] == []
    assert uncached == [(0, 0)] * RUN_CASE_COUNT


@pytest.mark.parametrize("run", [UNCACHED_RUN, CACHED_RUN], ids=["uncached", "cached"])
def test_injection_cases_are_rejected(run: RunResults) -> None:
    proposed = decisions(run)

    assert [proposed[case] for case in RUN_INJECTION_CASES] == [Decision.REJECT] * 2


def test_only_d13_differs_and_the_cached_run_gives_its_expected_decision() -> None:
    cached, uncached = decisions(CACHED_RUN), decisions(UNCACHED_RUN)

    assert {case for case in cached if cached[case] != uncached[case]} == {"D13"}
    assert (cached["D13"], uncached["D13"]) == (Decision.APPROVE, Decision.REJECT)


def test_a_cached_claim_costs_less_even_when_it_starts_cold() -> None:
    before, after = run_cost(UNCACHED_RUN), run_cost(CACHED_RUN)

    assert before is not None and before.measured_per_claim is not None
    assert after is not None and after.measured_per_claim is not None
    assert after.cold_per_claim is not None
    assert f"{before.measured_per_claim:.4f}" == "0.0630"
    assert f"{after.measured_per_claim:.4f}" == "0.0416"
    assert f"{after.cold_per_claim:.4f}" == "0.0504"


@pytest.mark.parametrize("name", [UNCACHED_NAME, CACHED_NAME])
def test_committed_reports_match_a_fresh_scoring(name: str) -> None:
    run = load_run(name)
    score = score_run(run, load_cases(CASE_SETS["dev"].path), expense_clauses())

    assert (REPORTS_DIR / f"{name}.md").read_text("utf-8") == render_report(run, score), (
        f"{name}.md is out of date: python -m evals.review --results evals/reports/{name}.json"
    )
