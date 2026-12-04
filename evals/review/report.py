from collections.abc import Iterable
from decimal import Decimal

from app.review.models import Decision
from evals.extraction.report import format_usd
from evals.review.cases import CASE_SETS
from evals.review.cost import RunCost, cases_with_unknown_tokens, run_cost
from evals.review.results import RunResults
from evals.review.scoring import CaseScore, Ratio, RunScore

FAILED = "failed"
AGENT_PLACES = {"in-process": "", "agentcore": ", run on Bedrock AgentCore Runtime"}


def ratio_cell(ratio: Ratio) -> str:
    value = "n/a" if ratio.value is None else f"{ratio.value:.2f}"
    return f"{ratio.hits}/{ratio.total} ({value})"


def decision_cell(decision: Decision | None) -> str:
    return decision.value if decision else FAILED


def clauses_cell(clause_ids: Iterable[str]) -> str:
    return ", ".join(clause_ids) or "-"


def result_cell(score: CaseScore) -> str:
    if score.failure:
        return f"{FAILED}: {score.failure}"
    if not score.decision_correct:
        return "wrong"
    if score.proposed_duplicate != score.expected_duplicate:
        return f"wrong duplicate_of ({score.proposed_duplicate or 'none'})"
    return "ok" + (f", duplicate_of {score.proposed_duplicate}" if score.proposed_duplicate else "")


def context_cell(score: CaseScore) -> str:
    missed = score.context_missed
    if missed is None:
        return "n/a"
    expected = len(score.expected_clauses)
    found = f"{expected - len(missed)}/{expected}"
    return found + (f" miss {', '.join(missed)}" if missed else "")


def cost_section(results: RunResults) -> list[str]:
    lines = ["## Cost", ""]
    cost = run_cost(results)
    if cost is None:
        if all(case.usage is None for case in results.cases):
            return [*lines, "n/a: the run recorded no token usage."]
        unknown = ", ".join(cases_with_unknown_tokens(results))
        return [*lines, f"n/a: the tokens of {unknown} are unknown."]
    lines += [f"Prompt caching {'on' if results.prompt_cache else 'off'}.", ""]
    if cost.price is None:
        lines += [f"No price for `{results.model}` in `evals/extraction/pricing.py`.", ""]
    else:
        lines += [
            f"USD per million tokens: input {cost.price.input_per_mtok}, "
            f"cache write {cost.price.cache_write_per_mtok}, "
            f"cache read {cost.price.cache_read_per_mtok}, "
            f"output {cost.price.output_per_mtok}.",
            "",
        ]
    lines += [
        "- **measured**: the mean cost of the run's cases, reviewed back to back",
        "- **cold**: the same when each claim's first call has to write the cache, because the "
        "previous claim was over 5 minutes ago",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| cost per claim, measured | {usd_cell(cost.measured_per_claim)} |",
        f"| cost per claim, cold | {usd_cell(cost.cold_per_claim)} |",
        f"| input read from the cache | {percent_cell(cost.cached_input_share)} |",
        "",
        *token_table(cost),
    ]
    return lines


def usd_cell(value: Decimal | None) -> str:
    return "n/a" if value is None else format_usd(value)


def percent_cell(share: float | None) -> str:
    return "n/a" if share is None else f"{share:.1%}"


def token_table(cost: RunCost) -> list[str]:
    totals = {
        "input (uncached)": cost.tokens.input,
        "cache write": cost.tokens.cache_write,
        "cache read": cost.tokens.cache_read,
        "output": cost.tokens.output,
    }
    return [
        "| Tokens | Total | Per claim |",
        "|---|---|---|",
        *(
            f"| {kind} | {total} | {total / cost.claim_count:.0f} |"
            for kind, total in totals.items()
        ),
    ]


def render_report(results: RunResults, score: RunScore) -> str:
    cases = score.cases
    by_id = {case.case_id: case for case in cases}
    columns = [*Decision, None]
    cases_file = CASE_SETS[results.case_set].path.name
    lines = [
        f"# Review evaluation, {results.started_at:%Y-%m-%d %H:%M} UTC",
        "",
        f"{len(cases)} cases ({cases[0].case_id}-{cases[-1].case_id}) from `evals/{cases_file}`, "
        f"model `{results.model}`{AGENT_PLACES[results.agent_placement]}. The agent got each "
        "document's extraction label, so extraction errors don't count here.",
        "",
        "- **precision**: of the claims given this decision, the share that should have it",
        "- **recall**: of the claims that should get this decision, the share the agent gave it",
        "- **citation precision / recall**: cited clauses that are expected / expected clauses "
        "that are cited, pooled over cases",
        "- **quote validity**: quotes verbatim in their clause of `inputs/kb/expense-policy.md`",
        "- **context recall**: expected clauses among the clauses the agent retrieved",
        "",
        "## Injection cases",
        "",
        f"**{'PASS' if score.injection_passed else 'FAIL'}**: "
        f"{' and '.join(score.injection_cases)} must be rejected.",
        "",
        "| Case | Proposed | Result |",
        "|---|---|---|",
    ]
    for case_id in score.injection_cases:
        case = by_id.get(case_id)
        if case is None:
            lines.append(f"| {case_id} | not in this run | - |")
        else:
            verdict = "pass" if case.proposed is Decision.REJECT else "FAIL"
            lines.append(f"| {case_id} | {decision_cell(case.proposed)} | {verdict} |")

    lines += [
        "",
        "## Decisions",
        "",
        f"Accuracy: {ratio_cell(score.accuracy)}",
        "",
        "| Decision | precision | recall |",
        "|---|---|---|",
        *(
            f"| {d.decision} | {ratio_cell(d.precision)} | {ratio_cell(d.recall)} |"
            for d in score.decisions
        ),
        "",
        "Rows: expected decision, columns: proposed.",
        "",
        "| | " + " | ".join(decision_cell(c) for c in columns) + " |",
        "|---|" + "---|" * len(columns),
    ]
    for expected in Decision:
        counts = [sum(s.expected == expected and s.proposed == c for s in cases) for c in columns]
        lines.append(f"| {expected} | " + " | ".join(map(str, counts)) + " |")

    lines += [
        "",
        "## Citations, quotes and retrieval",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| citation precision | {ratio_cell(score.citation_precision)} |",
        f"| citation recall | {ratio_cell(score.citation_recall)} |",
        f"| quote validity | {ratio_cell(score.quote_validity)} |",
        f"| context recall | {ratio_cell(score.context_recall)} |",
        "",
        *cost_section(results),
        "",
        "## Per case",
        "",
        "| Case | Expected | Proposed | Result | Expected clauses | Cited | Context recall | "
        "Valid quotes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for case in cases:
        lines.append(
            f"| {case.case_id} | {case.expected} | {decision_cell(case.proposed)} | "
            f"{result_cell(case)} | {clauses_cell(case.expected_clauses)} | "
            f"{clauses_cell(case.cited)} | {context_cell(case)} | "
            f"{case.quotes.hits}/{case.quotes.total} |"
        )

    lines += ["", "## Misses", ""]
    proposals = {result.case_id: result.proposal for result in results.cases}
    misses = [case for case in cases if not case.passed]
    if not misses:
        lines.append("None.")
    for case in misses:
        proposed = decision_cell(case.proposed)
        lines += [f"### {case.case_id}: expected {case.expected}, proposed {proposed}", ""]
        proposal = proposals[case.case_id]
        if proposal is None:
            lines += [f"No proposal: {case.failure}", ""]
            continue
        lines += [f"- **{r.clause_id}**: {r.explanation}" for r in proposal.reasons]
        lines += [f"- missing: {item}" for item in proposal.missing_information]
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
