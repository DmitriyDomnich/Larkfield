# T17 — Prompt caching

**Goal:** the agent costs less per claim without changing its answers. **Out of scope:** caching in
extraction (one Converse call per document, nothing repeats), caching the conversation within a
claim (Known gaps), changing the prompt or the tools.

## Acceptance criteria

| Criterion | How | Tested by | Browser |
|---|---|---|---|
| Prompt caching is enabled for the part of the agent's prompt that is the same on every call | `StrandsReviewAgent` keeps its one `cachePoint` (5-minute default TTL) after the system prompt; Claude reads tools → system → messages, so it caches the 5 tool definitions and the system prompt as one prefix (≈ 2,000–2,300 tokens). `prompt_cache=False`, passed only by the eval's `--no-prompt-cache`, sends no cache point. After run: every case has cache reads | `tests/review/test_agent.py` (cache point last in the system blocks, none with `prompt_cache=False`, tool specs identical for two claims with different clauses and duplicates); `tests/review/test_worker.py`, `tests/review/agentcore/test_server.py` (the worker's and the runtime's agent send the cache point); `tests/evals/test_review_prompt_cache_run.py` on the committed after run (cache reads in every case) | No |
| A report with cost per claim and the review evaluation results, before and after | Each case records its token usage (input, output, cache read, cache write); the review report gets a Cost section: USD per claim (measured and cold), tokens by kind, share of input read from cache. Before = `make eval-review args="--no-prompt-cache"`, after = `make eval-review`, both the 24 dev cases in-process; Results compares them, with T07's extraction cost added for the whole claim. Answers unchanged by the T16 method (Design decisions) | `tests/evals/test_review_run.py` (usage recorded, also for a failed case; `--no-prompt-cache`), `test_review_report.py` (Cost section, `n/a` for runs without usage), `test_review_recorded_run.py`, `test_review_prompt_cache_run.py` (the committed before / after runs: costs, decisions, reports) | No |
| Cache reads are visible in logs or a metric | `TokenUsage` gets `cache_read_tokens` / `cache_write_tokens` from Strands' `accumulated_usage`; the per-claim EMF line adds `BedrockCacheReadTokens` / `BedrockCacheWriteTokens`; the AgentCore contract carries them (unknown when a response lacks them); the dashboard token widgets plot them for `review` | `tests/core/test_metrics.py`, `tests/review/test_agent.py`, `tests/review/agentcore/test_contract.py` (a response without cache fields still parses, with them unknown), `test_server.py`, `test_client.py`, `tests/review/test_review_db.py` | No |

## Flow

```mermaid
sequenceDiagram
    participant A as StrandsReviewAgent (worker or AgentCore runtime)
    participant B as Bedrock Converse (eu. Sonnet 4.6)
    participant W as review worker
    A->>B: call 1: tools + system ‖ cachePoint ‖ claim
    B-->>A: cacheWrite ≈ 2,200 (or cacheRead, if a claim ran < 5 min ago)
    loop calls 2..n (KB searches, get_clause, proposal)
        A->>B: same prefix ‖ cachePoint ‖ claim + turns so far
        B-->>A: cacheRead ≈ 2,200, inputTokens = only the uncached rest
    end
    A-->>W: outcome + usage (input, output, cache read, cache write)
    W->>W: EMF line: BedrockInput/Output/CacheRead/CacheWriteTokens{Stage=review}
```

## Design decisions

- **Cached part: tool definitions + system prompt, one checkpoint after the system prompt** (the
  one T09 added, kept). Claude on Bedrock builds the prefix as tools → system → messages, so the
  checkpoint covers both. The `ReviewProposal` tool spec is the same for every claim: the per-claim
  quote / duplicate check is a validator, not part of the schema (checked: same spec JSON for
  different clauses and duplicates). *Rejected:* a checkpoint after the tools (≈ 750 tokens, below
  the 1,024 minimum, never written); a conversation checkpoint (beyond the ticket, Known gaps);
  Strands `CacheConfig(strategy="auto")` for the system prompt (same request, more config; 1.64
  honours the hand-placed point).
- **5-minute TTL** (no `ttl` field). Calls within a claim are seconds apart, so both TTLs hit
  there; they differ only for a claim's first call 5–60 min after the previous claim. At a few
  claims a day the 1-hour TTL would mostly write at 2× instead of 1.25×. *Rejected:* `ttl: "1h"`.
- **Before = a run without any cache point, after = the cached run.** Today's code already has the
  checkpoint, so "before T17" would hide the saving. `StrandsReviewAgent(prompt_cache: bool = True)`;
  only the eval passes `False` (`--no-prompt-cache`), recorded as `prompt_cache` in the results
  (default `True`: older runs had the checkpoint). *Rejected:* a worker setting (a production
  switch nobody should turn off); three runs (adds today's checkpoint, which is the after setup).
- **Cost from recorded usage.** `CaseResult.usage` (input, output, cache read, cache write; also
  from a failed case's `BedrockRunError`); price = input × $3.30 + cache write × $4.125 + cache read
  × $0.33 + output × $16.50 per MTok (eu Sonnet 4.6, [pricing](https://aws.amazon.com/bedrock/pricing/)),
  `ModelPrice` in `evals/extraction/pricing.py` gets the two cache rates. Per claim = mean over all
  cases of the run. **Cold** per claim = measured + first-call cache read × (write − read) rate: what
  a claim costs when the previous one was > 5 min ago (production). Strands only gives a
  claim's totals, so the first-call read comes from the run, and only when the totals show it: the
  run's first claim wrote the prefix once (its size) and no later claim wrote, so every later claim
  that read anything read it on its first call. Otherwise (a later claim wrote, e.g. in another
  region, or the first wrote more than once) Cold is `n/a` rather than a guess. *Rejected:* recording
  each claim's first call (one more field in the contract, only for this number). A case whose tokens
  are unknown (the AgentCore call gave no answer, or an older runtime reported no cache tokens) makes
  the run's cost `n/a`, naming it; runs without any usage show `n/a`. A proposal from another model
  than `REVIEW_MODEL_ID` stops the run.
- **Answers unchanged = the T16 method:** after vs before on the 24 dev cases; a differing case gets
  2 more cached and 2 uncached runs (`--ids`, with its `process_after` cases) and counts as changed
  only if it differs cached and not uncached. Rechecks and uncached runs are never the recorded run
  (`latest_results` takes the newest cached in-process run that isn't partial; `--ids` / `--cases`
  runs record `is_partial`). D14 / D16 rejected in both. *Rejected:* the holdout
  set (it judges prompt changes; the prompt doesn't change); comparing with
  `review-2026-11-13-1307` only (two weeks of model drift would count against caching).
- **Eval in-process:** the cache lives in Bedrock, so AgentCore doesn't change it; the worker is
  checked by two claims on the local stack, the AgentCore path by its tests only (Known gaps). *Rejected:* both runs through AgentCore (same tokens, more
  moving parts).
- **Metrics in the existing EMF line** ([EMF](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Embedded_Metric_Format_Specification.html)):
  the log line is the log, CloudWatch makes it the metric; written for every stage (0 for
  extraction), plotted for `review`. `BedrockInputTokens` keeps Bedrock's meaning, uncached input
  only, labelled "uncached" on the dashboard. A response without the contract's cache fields
  still parses, with them unknown (`None`): the previous release's runtime caches without reporting
  it, so 0 would be false. Unknown counts are left out of the EMF line. *Rejected:* a log line only (no graph
  or alarm later).

## Questions

- **Is the cached part long enough to be cached at all?** Yes. System prompt 5,841 characters (972
  words), the 5 tool specs 2,832 characters of JSON (`ReviewProposal` 1,689): ≈ 2,000–2,300 tokens
  at 3.5–4 characters per token. Sonnet 4.6 needs 1,024 tokens per checkpoint, counted over the
  whole prefix before it, tools included
  ([limits](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html#prompt-caching-models)).
  Below the minimum Bedrock still answers but caches nothing, silently, which is why the after run
  must show cache writes / reads; the exact prefix size is the first call's `cacheWriteInputTokens`
  (Results). Tools alone (≈ 750) would not qualify. Every claim makes at least 2 calls (a tool, then
  the proposal), and 1.25 + 0.1 < 2, so caching never costs more per claim.
- **What would invalidate it between calls?** Any byte change before the checkpoint: the system
  prompt, a tool's name, docstring or parameters, the `ReviewProposal` schema, the tool order, or
  the model id, i.e. a deploy that touches `prompts.py`, `proposal.py`, the tool docstrings in
  `agent.py`, or a Strands upgrade that formats tool specs differently (one cold write, then hits
  again). No hit for 5 min expires it: at production volume most claims start cold. The `eu.`
  inference profile can serve a call from another region / server, which writes a new entry
  ("at times of high demand … increased cache writes"), and a request sent before an identical one
  has started answering writes too; the worker reviews one claim at a time and a claim's calls are
  sequential, so that doesn't happen here. Not invalidating: the claim data, the answered-requests
  note and KB results (all after the checkpoint), and Strands forcing `toolChoice` on a proposal
  retry (affects only message blocks,
  [Anthropic](https://docs.anthropic.com/en/docs/build-with-claude/prompt-caching#what-invalidates-the-cache)).

## Configuration

No new settings or IAM. Terraform `modules/monitoring`: the token widgets add
`BedrockCacheReadTokens` / `BedrockCacheWriteTokens` for `review`. Eval: `--no-prompt-cache`;
`MODEL_PRICES` gets cache write / read rates.

## Known gaps

- The conversation isn't cached: every call resends the claim and all KB results so far, likely
  most of a review's input. Next saving: a moving checkpoint on the last user message (Strands
  `messages_ttl`), measured the same way.
- The eval runs cases back to back, so a case's first call reads the previous case's entry; the
  Cold figure is the production estimate.
- Cross-region routing can turn reads into writes under load; the metrics show it.
- Extraction isn't cached.
- Not deployed for this ticket: the CloudWatch metrics, the dashboard lines and the AgentCore path
  with caching are covered by tests and Terraform's checks, not seen live.

## Testing

- **Unit:** cache point present / absent and stable tool specs (`test_agent.py`); usage with cache
  fields from `accumulated_usage`; EMF line fields (`test_metrics.py`); contract with and without
  cache fields, server and client passing them (`tests/review/agentcore/`); eval usage per case,
  `--no-prompt-cache`, Cost section and `n/a` (`tests/evals/`); the committed run still matches its
  `.md`.
- **Integration:** `test_review_db.py`: the worker's EMF line carries the cache fields.
- **Manual:** `make eval-review args="--no-prompt-cache"`, then `make eval-review`; rechecks for any
  differing case; two claims through the UI on the local stack within 5 min (dev workers at 0): the
  worker's EMF line has a cache write for the first, only reads for the second.

## Results

2026-11-30, 24 dev cases in-process, Sonnet 4.6: before `review-no-prompt-cache-2026-11-30-0955`, after
`review-2026-11-30-1002`.

| Per claim | Before | After, measured | After, cold |
|---|---|---|---|
| Review | $0.0630 | $0.0416 (−34.0 %) | $0.0504 (−20.0 %) |
| Whole claim, with T07's extraction ($0.0257) | $0.0887 | $0.0673 (−24.1 %) | $0.0761 (−14.2 %) |

- **Cache:** the prefix is 2,412 tokens. D01's first call wrote it, the run's other 75 calls read it:
  51.5 % of the input. Reads per case are 2,412 × its calls (2–6). Both runs sent about the same
  input (345,868 and 351,373 tokens); the after run's own tokens without caching would cost $0.0639.
- **Answers unchanged:** accuracy 22/24 before, 23/24 after; D14 and D16 rejected in both; citation
  and quote scores identical. D13 alone differed (reject before, approve after); with the
  rechecks (reports not committed): approve 3 of 3 cached, 2 of 3 uncached, so model variance. D09,
  D20 and E01 cite different clauses for the same decision.
- **Local stack:** two claims 49 s apart. EMF lines: the first wrote 2,412 and read 4,824 ($0.0438,
  −22.0 % against its tokens uncached), the second wrote 0 and read 7,236 ($0.0391, −35.5 %).

## Commit plan

- [x] 1. Agent and metrics: `StrandsReviewAgent(prompt_cache=True)` (cache point last in the system blocks, none when off, tool specs identical across claims); cache tokens in `TokenUsage` from `accumulated_usage`, the per-claim EMF line, the AgentCore contract (default 0), server and client; dashboard token widgets plot them for `review` — criteria 1, 3 — `add the prompt cache switch to the review agent, cache read and write tokens to the token usage, the metric line, the agentcore contract and the dashboard`
- [x] 2. Eval: usage per case (also for a failed case), `prompt_cache` in the results, `--no-prompt-cache`; cache rates in `ModelPrice`; Cost section in the review report (`n/a` without usage); committed reports re-rendered — criteria 1, 2 — `record token usage per review eval case, add --no-prompt-cache and the cost section to the review report`
- [x] 3. Before / after runs, rechecks, a test on the committed runs, Results with the whole-claim cost — criteria 1, 2 — `add the before and after prompt caching review runs and their results to the spec`
- [x] 4. Code review fixes: frozen-run test independent of the case file; unknown tokens instead of 0 (no answer from AgentCore, an older runtime); Cold `n/a` when the totals don't show the first calls; a model mismatch stops the eval; partial runs marked; verify-tests base branch — criteria 2, 3 — `fix the review findings: unknown tokens instead of zero, cold cost only when known, partial eval runs marked, the verify-tests base`
