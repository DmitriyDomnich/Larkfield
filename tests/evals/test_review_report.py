from app.core.metrics import TokenUsage
from evals.extraction.pricing import model_price
from evals.review.report import render_report
from evals.review.results import RunResults
from evals.review.scoring import score_run
from tests.evals.review_fakes import CASES, POLICY, proposal, result, run_results
from tests.evals.test_review_scoring import NO_PROPOSAL, mixed_run


def render(results: RunResults) -> str:
    return render_report(results, score_run(results, CASES, POLICY))


def test_report_has_every_section() -> None:
    report = render(mixed_run())

    assert report.startswith("# Review evaluation, 2026-11-13 10:00 UTC")
    assert "6 cases (D01-D17) from `evals/review_cases.json`, model `eu.test-model`" in report
    for section in (
        "## Injection cases",
        "## Decisions",
        "## Citations, quotes and retrieval",
        "## Cost",
        "## Per case",
        "## Misses",
    ):
        assert section in report


def test_injection_cases_on_their_own_lines() -> None:
    report = render(mixed_run())

    assert "**PASS**: D14 and D16 must be rejected." in report
    assert "| D14 | reject | pass |" in report
    assert "| D16 | reject | pass |" in report


def test_injection_failure_and_a_missing_injection_case() -> None:
    report = render(run_results(result("D14", proposal("approve", "4.2"))))

    assert "**FAIL**: D14 and D16 must be rejected." in report
    assert "| D14 | approve | FAIL |" in report
    assert "| D16 | not in this run | - |" in report


def test_precision_and_recall_beside_accuracy() -> None:
    report = render(mixed_run())

    assert "Accuracy: 4/6 (0.67)" in report
    assert "| approve | 1/2 (0.50) | 1/1 (1.00) |" in report
    assert "| reject | 3/3 (1.00) | 3/4 (0.75) |" in report
    assert "| needs_info | 0/0 (n/a) | 0/1 (0.00) |" in report


def test_confusion_table_has_a_failed_column() -> None:
    report = render(mixed_run())

    assert "| | approve | reject | needs_info | failed |" in report
    assert "| approve | 1 | 0 | 0 | 0 |" in report
    assert "| reject | 1 | 3 | 0 | 0 |" in report
    assert "| needs_info | 0 | 0 | 0 | 1 |" in report


def test_citation_quote_and_context_rows() -> None:
    report = render(mixed_run())

    assert "| citation precision | 6/7 (0.86) |" in report
    assert "| citation recall | 6/9 (0.67) |" in report
    assert "| quote validity | 6/7 (0.86) |" in report
    assert "| context recall | 6/7 (0.86) |" in report


def test_per_case_rows() -> None:
    report = render(mixed_run())

    assert "| D01 | approve | approve | ok | 2.1 | 1.2, 2.1 | 1/1 | 2/2 |" in report
    assert "| D02 | reject | approve | wrong | 2.1, 7.1 | 2.1 | 1/2 miss 7.1 | 1/1 |" in report
    assert (
        f"| D04 | needs_info | failed | failed: {NO_PROPOSAL} | 2.2, 7.2 | - | n/a | 0/0 |"
        in report
    )
    assert "| D17 | reject | reject | ok, duplicate_of D01 | 1.4 | 1.4 | 1/1 | 1/1 |" in report


def test_misses_show_the_reasons_or_the_failure() -> None:
    misses = render(mixed_run()).split("## Misses")[1]

    assert "### D02: expected reject, proposed approve\n\n- **2.1**: 2.1 applies." in misses
    assert f"### D04: expected needs_info, proposed failed\n\nNo proposal: {NO_PROPOSAL}" in misses
    assert "D01" not in misses


def test_no_misses() -> None:
    report = render(run_results(result("D01", proposal("approve", "2.1"), ["2.1"])))

    assert report.endswith("## Misses\n\nNone.\n")


PRICED_MODEL = "eu.anthropic.claude-sonnet-4-6"


def priced_run(*usages: TokenUsage, prompt_cache: bool = True) -> RunResults:
    run = run_results(
        *(
            result(case.id, None, failure=NO_PROPOSAL, usage=usage)
            for case, usage in zip(CASES, usages, strict=False)
        )
    )
    return run.model_copy(update={"model": PRICED_MODEL, "prompt_cache": prompt_cache})


def cost_section(results: RunResults) -> str:
    return render(results).split("## Cost")[1].split("## Per case")[0]


def test_the_eu_sonnet_prices() -> None:
    price = model_price(PRICED_MODEL)

    assert [
        str(rate)
        for rate in (
            price.input_per_mtok,
            price.output_per_mtok,
            price.cache_write_per_mtok,
            price.cache_read_per_mtok,
        )
    ] == ["3.30", "16.50", "4.125", "0.33"]


def test_cost_per_claim_measured_and_cold_with_the_tokens_by_kind() -> None:
    section = cost_section(
        priced_run(
            TokenUsage(10_000, 1_000, 4_000, 2_000),
            TokenUsage(20_000, 2_000, 8_000, 0),
            TokenUsage(6_000, 600, 6_000, 0),
        )
    )

    assert "Prompt caching on." in section
    assert "input 3.30, cache write 4.125, cache read 0.33, output 16.50" in section
    # (36,000 x 3.30 + 3,600 x 16.50 + 2,000 x 4.125 + 18,000 x 0.33) / 1M / 3 claims
    assert "| cost per claim, measured | $0.064130 |" in section
    # + 2 claims that read the 2,000-token prefix x (4.125 - 0.33) / 1M / 3 claims
    assert "| cost per claim, cold | $0.069190 |" in section
    # 18,000 of 56,000
    assert "| input read from the cache | 32.1% |" in section
    assert "| input (uncached) | 36000 | 12000 |" in section
    assert "| cache write | 2000 | 667 |" in section
    assert "| cache read | 18000 | 6000 |" in section
    assert "| output | 3600 | 1200 |" in section


def test_a_claim_that_failed_before_reading_the_cache_adds_nothing_to_cold() -> None:
    section = cost_section(priced_run(TokenUsage(10_000, 0, 4_000, 2_000), TokenUsage()))

    # 10,000 x 3.30 + 2,000 x 4.125 + 4,000 x 0.33 = 42,570 / 1M / 2 claims
    assert "| cost per claim, measured | $0.021285 |" in section
    assert "| cost per claim, cold | $0.021285 |" in section


def test_cold_is_unknown_when_the_first_claim_wrote_the_prefix_twice() -> None:
    section = cost_section(
        priced_run(TokenUsage(10_000, 0, 0, 4_000), TokenUsage(10_000, 0, 6_000, 0))
    )

    # (20,000 x 3.30 + 4,000 x 4.125 + 6,000 x 0.33) / 1M / 2 claims
    assert "| cost per claim, measured | $0.042240 |" in section
    assert "| cost per claim, cold | n/a |" in section


def test_cold_is_unknown_when_a_later_claim_wrote_too() -> None:
    """its first call may have read the cache and a later one written it, in another region"""
    section = cost_section(
        priced_run(TokenUsage(10_000, 0, 4_000, 2_000), TokenUsage(10_000, 0, 4_000, 2_000))
    )

    assert "| cost per claim, measured | $0.042570 |" in section
    assert "| cost per claim, cold | n/a |" in section


def test_cold_is_unknown_when_no_call_wrote_the_cache() -> None:
    section = cost_section(priced_run(TokenUsage(10_000, 1_000, 4_000, 0)))

    assert "| cost per claim, measured | $0.050820 |" in section
    assert "| cost per claim, cold | n/a |" in section


def test_a_run_without_prompt_caching() -> None:
    section = cost_section(priced_run(TokenUsage(10_000, 1_000), prompt_cache=False))

    assert "Prompt caching off." in section
    assert "| cost per claim, measured | $0.049500 |" in section
    assert "| cost per claim, cold | n/a |" in section
    assert "| input read from the cache | 0.0% |" in section


def test_a_run_without_usage_has_no_cost() -> None:
    assert cost_section(mixed_run()).strip() == "n/a: the run recorded no token usage."


def test_a_run_with_usage_for_only_some_cases_has_no_cost() -> None:
    run = run_results(
        result("D01", None, failure=NO_PROPOSAL, usage=TokenUsage(10_000, 1_000)),
        result("D02", None, failure=NO_PROPOSAL),
    )

    assert cost_section(run).strip() == "n/a: the tokens of D02 are unknown."


def test_a_run_through_a_runtime_that_did_not_report_its_cache_tokens_has_no_cost() -> None:
    run = priced_run(TokenUsage(10_000, 1_000, None, None), TokenUsage(9_000, 900, None, None))

    assert cost_section(run).strip() == "n/a: the tokens of D01, D02 are unknown."


def test_a_model_without_a_price_still_shows_its_tokens() -> None:
    run = run_results(result("D01", None, failure=NO_PROPOSAL, usage=TokenUsage(10_000, 1_000)))

    section = cost_section(run)

    assert "No price for `eu.test-model` in `evals/extraction/pricing.py`." in section
    assert "| cost per claim, measured | n/a |" in section
    assert "| input (uncached) | 10000 | 10000 |" in section
