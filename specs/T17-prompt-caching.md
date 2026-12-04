# T17 — Prompt caching

**Goal:** the agent costs less per claim without changing its answers. **Out of scope:** caching in
extraction or within a claim's conversation, changing the prompt or the tools.

## Acceptance criteria

| Criterion | How | Tested by | Browser |
|---|---|---|---|
| Prompt caching is enabled for the part of the agent's prompt that is the same on every call | One `cachePoint` after the system prompt caches the 5 tool definitions and the prompt; `prompt_cache=False` (eval only) sends none | `tests/review/test_agent.py`, `test_worker.py`, `tests/review/agentcore/test_server.py`, `tests/evals/test_review_prompt_cache_run.py` | No |
| A report with cost per claim and the review evaluation results, before and after | Each case records its tokens; the report's Cost section has USD per claim (measured, cold), tokens by kind and the cached share. Before = `--no-prompt-cache`, after = cached, 24 dev cases | `tests/evals/test_review_run.py`, `test_review_report.py`, `test_review_recorded_run.py`, `test_review_prompt_cache_run.py` | No |
| Cache reads are visible in logs or a metric | `BedrockCacheReadTokens` / `BedrockCacheWriteTokens` in the per-claim EMF line and on the dashboard; the AgentCore contract carries the counts | `tests/core/test_metrics.py`, `tests/review/test_agent.py`, `test_review_db.py`, `tests/review/agentcore/` | No |

## Flow

```mermaid
sequenceDiagram
    participant A as StrandsReviewAgent
    participant B as Bedrock Converse
    participant W as review worker
    A->>B: call 1: tools + system ‖ cachePoint ‖ claim
    B-->>A: cache write 2,412 (read, if a claim ran < 5 min ago)
    loop calls 2..n
        A->>B: same prefix ‖ cachePoint ‖ claim + turns so far
        B-->>A: cache read 2,412, the rest uncached
    end
    A-->>W: outcome + usage, written as one EMF line
```

## Design decisions

- **One checkpoint after the system prompt** (T09's): Claude reads tools → system → messages, so it covers both; the per-claim checks are a validator, so the proposal's tool spec never changes. *Rejected:* a checkpoint after the tools (≈ 750 tokens, under the 1,024 minimum); one on the conversation (beyond the ticket); Strands `CacheConfig` (same request).
- **5-minute TTL:** it restarts on every hit, so a claim's calls share it. 1 hour (writes at 2×, not 1.25×) pays off above about 4–5 spread-out claims a day. *Rejected:* `ttl: "1h"`.
- **Before = a run without any cache point,** since the code already had one. *Rejected:* a worker setting (nobody should turn it off in production); three runs.
- **Cost from recorded usage:** the mean over all cases at eu Sonnet 4.6 [prices](https://aws.amazon.com/bedrock/pricing/) (per MTok: input $3.30, cache write $4.125, cache read $0.33, output $16.50). Unknown tokens make it `n/a`; a proposal from another model stops the run.
- **Cold** = measured, with each claim's first call writing the prefix instead of reading it (production: the previous claim was > 5 min ago). Derived from the run's totals when only its first claim wrote, else `n/a`. *Rejected:* recording each claim's first call (a contract field for one number).
- **Answers unchanged = the T16 method:** a case whose decision differs is rerun 2× cached and 2× uncached and counts only if it differs cached and not uncached. `latest_results` skips uncached and partial runs. *Rejected:* the holdout set (it judges prompt changes); comparing with `review-2026-11-13-1307` (model drift).
- **Eval in-process:** the cache lives in Bedrock, AgentCore doesn't change it. *Rejected:* both runs through AgentCore.
- **Metrics in the existing EMF line:** `BedrockInputTokens` stays uncached input. Counts an older runtime doesn't report are unknown and left out, not 0; a review AgentCore gave no answer for writes no token metrics. *Rejected:* a log line only (no graph or alarm).

## Questions

- **Is the cached part long enough?** Yes, 2,412 tokens; Sonnet 4.6 needs 1,024 over the whole prefix, below that Bedrock silently caches nothing ([limits](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)). A claim makes at least 2 calls and 1.25 + 0.1 < 2, so caching never costs more.
- **What would invalidate it?** Any byte change before the checkpoint (prompt, tool names, docstrings or parameters, proposal schema, tool order, model id, a Strands upgrade that formats tool specs differently), 5 min without a hit, or a call served in another region. Not the claim, KB results or a forced `toolChoice` ([Anthropic](https://docs.anthropic.com/en/docs/build-with-claude/prompt-caching#what-invalidates-the-cache)).

## Configuration

No new settings or IAM. Terraform `modules/monitoring`: two token widget lines. Eval: `--no-prompt-cache`.

## Known gaps

- The conversation isn't cached: every call resends the claim and the KB results so far. Next saving: a moving checkpoint on the last user message.
- Cross-region routing can turn reads into writes under load; the metrics show it.
- Not deployed for this ticket: the CloudWatch metrics, the dashboard and the AgentCore path weren't seen live.

## Testing

- **Unit:** `tests/review/`, `tests/evals/`, `tests/core/test_metrics.py`. **Integration:** `test_review_db.py`.
- **Manual:** both eval runs, rechecks of differing cases, two claims on the local stack within 5 min.

## Results

2026-11-30, `review-no-prompt-cache-2026-11-30-0955` (before) and `review-2026-11-30-1002` (after):

| Per claim | Before | After, measured | After, cold |
|---|---|---|---|
| Review | $0.0630 | $0.0416 (−34.0 %) | $0.0504 (−20.0 %) |
| Whole claim, with T07's extraction ($0.0257) | $0.0887 | $0.0673 (−24.1 %) | $0.0761 (−14.2 %) |

- **Cache:** one write, 75 reads of 2,412 tokens, 51.5 % of the input; both runs sent about the same input.
- **Answers unchanged:** 22/24 before, 23/24 after, D14 / D16 rejected, citation and quote scores identical. Only D13 differed (reject before, approve after); rechecks (not committed): approve 3 of 3 cached, 2 of 3 uncached, so model variance.
- **Local stack:** two claims 49 s apart; the first wrote 2,412 and read 4,824 (−22.0 % against uncached), the second wrote 0 and read 7,236 (−35.5 %).
- **Reviews:** `/verify-tests` found 8 test gaps in the first slice, fixed; `/code-review` twice, 9 of 10 important findings fixed.
