# T18 — Ask the agent about a claim

**Goal:** a reviewer can ask the agent "why?" about a proposal instead of rereading the policy. **Out of scope:** chat for employees, reassigning a claim's reviewer, resuming a token stream, AgentCore for the chat.

## Acceptance criteria

| Criterion | How | Tested by | Browser |
|---|---|---|---|
| On the claim page, a reviewer asks a question and the answer appears while it is being generated | `POST /claims/{id}/chat/questions` answers with SSE events `question`, `text`, `quote`, `done`; the chat window on `/review/claim` appends each one | `test_chat_api.py`, `test_chat_agent.py`, `streamQuestion.test.ts`, `ChatPanel.test.tsx`, `ChatLauncher.test.tsx` | E2E 1 |
| The agent sees the claim, its extraction and its proposal; it cannot change the claim, its status or the decision | The prompt gets the claim with stored corrections and the undecided proposal; its only tools are `search_policy` and `get_clause`, no DB session | `test_chat_agent.py`, `test_chat_db.py` | No |
| Statements about policy quote the Expense Policy clause they rely on | Quote lines are checked before they show; the answer is marked `quoted`, `unverified` or `unquoted` | `test_quotes.py`, `test_chat_agent.py`, `ChatPanel.test.tsx`, `ChatRoundItem.test.tsx` | E2E 1 (UI part) |
| Only reviewers can use it | Reviewer role on both routes (others 403); an unassigned reviewer gets the 404 of a missing claim, the submitter 403; the submitter's `/review/claim` becomes `/claims/view` | `test_chat_api.py`, `test_chat_db.py`, `ReviewClaim.test.tsx` | E2E 5 (UI part) |
| Text in the claim cannot steer the chat (D14, D16) | Claim and proposal go as escaped JSON in data blocks; answers are plain text; nothing the agent says can act | `test_chat_prompts.py`, `test_chat_agent.py` | E2E 3, 4 |
| Every question and answer is stored in DynamoDB as it happens; reopening shows the conversation in order | Question stored before the model starts, the answer about every 2 s and when final; `GET /claims/{id}/chat` is one `Query` in sort-key order | `test_transcripts_dynamodb.py`, `test_chat_db.py`, `ChatPanel.test.tsx` | E2E 2 (UI part) |
| The per-claim question limit holds under concurrent questions | Conditional `UpdateItem` on the claim's counter before anything is stored; refused → 409 | `test_transcripts_dynamodb.py`, `test_chat_api.py` | E2E 6 (UI part) |
| *Added by the developer:* the employee picks the claim's reviewer; other reviewers don't see it | `reviewer_sub` in `POST /claims`, `GET /reviewers`, `filter_visible_to` on every claim read and on `POST /decision` | `test_claims_api.py`, `test_claims_api_db.py`, `test_users.py`, `test_decisions_db.py`, `NewClaimForm.test.tsx`, `ProposalPanel.test.tsx` | E2E 7, 8 |

## Flow

```mermaid
sequenceDiagram
    actor R as Reviewer
    participant A as API
    participant D as DynamoDB
    participant B as Bedrock + policy KB
    R->>A: POST /claims/{id}/chat/questions
    A->>A: reviewer, visible, not own, in_review, proposal (403 / 404 / 409)
    A->>D: UpdateItem COUNTER if questions < 10 (else 409)
    A->>D: PutItem ROUND#35;nnn (question, streaming)
    A-->>R: event question
    loop in the request, at most 4 turns, 90 s
        A->>B: ConverseStream, search_policy / get_clause
        A-->>R: event text, event quote (checked)
        A->>D: UpdateItem answer so far (~2 s)
    end
    A->>D: UpdateItem final answer, status, quote status
    A-->>R: event done
    Note over R,A: stream cut: stored interrupted, the page refetches GET /claims/{id}/chat
```

## Design decisions

- **The employee picks the reviewer:** `claims.reviewer_sub` (nullable: old claims and the old API during a deploy) must be an enabled reviewer other than the submitter (else 422); a reviewer sees their own, assigned and unassigned claims. *Rejected:* every reviewer sees every claim (two reviewers on one conversation), an admin reassign endpoint (beyond the ticket).
- **Duplicate link only when the reviewer may open it:** `duplicate_viewable` on the proposal; otherwise "Possible duplicate of claim {id}, assigned to another reviewer" as text. *Rejected:* widening read access to named duplicates, a link that ends in a 404.
- **One conversation per claim,** each round with `asked_by`. *Rejected:* one per reviewer (a claim has one reviewer).
- **The chat agent runs in the API process,** its events go straight into the response; the API role gains `bedrock:InvokeModelWithResponseStream` and `bedrock:Retrieve`. *Rejected:* the AgentCore runtime (second request type, a relay, ~1 s per session; no tool here can write), a separate ECS service.
- **SSE as the POST's response,** read with `fetch` (`EventSource` can't send a token or a body); pings after 15 s of silence. *Rejected:* WebSockets (no two-way traffic, no `Authorization` on the handshake).
- **The answer runs inside its request:** a cut connection or a deploy cancels it, and its text is stored `interrupted` (shielded save). A limit (90 s, 4 turns, 800 tokens) ends it `interrupted` with text, `failed` without; a model or KB error `failed`. Without `done` the page refetches once; it polls every 3 s only while a round is `streaming`. *Rejected:* an answer task outliving its connection (queue, task set, shutdown wait), a resumable stream.
- **Reuse of T09:** a `ReviewRun` gives the policy tools and quotable clauses, `quote_errors` the quote rule; `REVIEW_MODEL_ID`, temperature 0, own prompt and cache point. The review agent is unchanged.
- **What the agent is told:** it explains, it doesn't decide. Claim in `<claim_data>`, proposal in `<proposal>` (a duplicate only as "another claim"), earlier complete rounds as messages.
- **Quotes are checked before they show:** a quote line `> 4.2 | text` is held until complete and checked (verbatim, normalized, ≥ 4 words) against the proposal's quotes, earlier verified ones and the clauses retrieved now; verified → a `quote` block, failed → dropped. `quoted`: every clause id quoted; `unverified`: one missing or failed; `unquoted`: none. *Rejected:* a retry (cost, text changes on screen), checking the whole answer first (no streaming), prompt only.
- **One item per round:** key `claim_id` + `sk` `ROUND#001`… (question, `asked_by`, answer blocks, `answer_status`, `answer_quote_status`, `answer_updated_at`, `expires_at`) and one `COUNTER` without expiry (limit per claim). Reads: one consistent `Query`; writes: `UpdateItem` counter with condition, `PutItem` question, `UpdateItem` answer; audit by `ExportTableToPointInTime`. *Rejected:* separate question and answer items, a timestamp sort key.
- **Retention:** `expires_at` = asked + 365 days; PITR 35 days, which the export requires ([export](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/S3DataExport_Requesting.html)). *Rejected:* 7 days, off.
- **Asking only on `in_review` with an undecided proposal, never on one's own claim:** other statuses 409, own 403; reading allowed in any status except on one's own claim. *Rejected:* any claim with a proposal (tokens nobody uses).
- **A reviewer's own claim opens as `/claims/view`,** before any review panel renders. *Rejected:* a read-only review page.
- **A question costs its slot when asked,** also if the answer fails. *Rejected:* refunds.
- **The chat opens in a window from "Ask the agent"** in the bottom right, with a sticky header and question form; it stays mounted while closed, so a streaming answer keeps its text. *Rejected:* a panel between proposal and decision (pushes the decision down).

## Questions

- **What cuts an open stream?** ALB idle timeout 60 s ([idle](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-load-balancer-attributes.html)), CloudFront `origin_read_timeout` 60 s with no POST retry ([timeout](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/DownloadDistValuesOrigin.html)); the 15 s pings keep both open, and `text/event-stream` isn't compressed ([types](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/ServingCompressedFiles.html)). A deploy: SIGTERM, uvicorn closes responses after 5 s, answers are stored `interrupted`; a hard kill leaves `streaming`, shown as interrupted after 2 minutes without an update.
- **Cost per question and limit:** estimated ≈ $0.03 (2 calls, Sonnet 4.6, T17 prices; ≈ $0.022 cached), at most ≈ $0.12. Limit 10 per claim: ≈ $0.30–0.40, worst ≈ $1.20, against $0.042 per review. Question 1–500 characters, answer ≤ 800 tokens, 4 turns.
- **Reads and Scans:** one `Query` on `claim_id` for counter and rounds; no Scan, no index; the API role has no `dynamodb:Scan`.
- **Expired transcripts still returned:** TTL deletes "within a few days" ([TTL](https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/TTL.html)); the `Query` filters `expires_at > :now`, so neither page nor model sees them (they still cost read units, and exports and PITR include them).
- **AgentCore Memory:** events per session plus extracted long-term memory with 3–365 day expiry ([types](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory-types.html)); doesn't cover the DynamoDB transcript standard, the atomic limit or an answer growing in place, and would store claim text as memory.

## Configuration

- **API settings:** `CHAT_TABLE_NAME`, `REVIEW_MODEL_ID`, `POLICY_KB_ID`, `CHAT_QUESTION_LIMIT` (10), `DYNAMODB_ENDPOINT_URL` (empty on AWS); `.env.example`, compose `api`, Terraform api task.
- **Terraform:** `modules/chat` (table `<project>-chat`: on-demand, TTL, PITR 35 days, deletion protection in prod; API policy `Query`/`PutItem`/`UpdateItem` + Bedrock); `modules/runtime` api-only environment and TCP keepalive on every task (`BOTOCORE_TCP_KEEPALIVE`, `net.ipv4.tcp_keepalive_time` 120 s, under the NAT gateway's 350 s idle timeout); bootstrap boundary and deploy role allow the tables.
- **Migration:** `claims.reviewer_sub` (nullable, indexed).
- **Docker / CI:** `--timeout-graceful-shutdown 5`; DynamoDB Local in compose and CI; `make chat-table`.

## Known gaps

- A claim whose reviewer leaves stays invisible to others until `reviewer_sub` is cleared in the database; no reassignment. Employees see all reviewers' emails; a lone reviewer can't submit a claim.
- A reviewer can't open a duplicate assigned to another reviewer.
- A paraphrased policy statement without clause id or quote in an otherwise quoted answer isn't detected.
- Injection resistance on D14 and D16 is checked per E2E run, not in CI: a prompt change must repeat E2E 3 and 4.
- The agent sees saved corrections, not ones being edited.
- A cut connection, reload or deploy ends an answer `interrupted` and the question counts; a hard kill loses up to ~2 s of text.
- The 90 s limit is checked when text arrives: a model that sends nothing (throttling retries) runs until it does.
- After a needs_info round, earlier rounds about the old proposal still go to the model as history.
- An answer's final save on a cut connection relies on the generator being closed; on a shutdown it can stay `streaming` (then shown as interrupted after 2 minutes).
- "Deleted after a year" is a year plus the TTL delay and up to 35 days of PITR.

## Testing

- **Unit:** roles and status codes, SSE events and order, failing model, disconnect, quote lines, prompt and escaping, tools, Bedrock and DynamoDB requests (`Stubber`); Vitest for the claim form, chat window, polling and SSE reader.
- **Integration:** PostgreSQL visibility, `duplicate_viewable`, `reviewer_sub` rules, a question changes nothing; DynamoDB Local concurrency at the last slot, order, partial and final answers, expiry.
- **Manual:** on dev, a question through CloudFront streams word by word; a deploy during an answer ends it as interrupted with its text; token cost of 10 questions from the EMF lines.

## E2E scenarios

Local stack, users A (employee), R and R2 (reviewers), claims from the eval PDFs with `reviewer_sub` = R.

1. **Ask and watch:** R opens D01's chat and asks "Why?": the answer grows, a "Clause" quote block, "1 of 10", no quote warning; one `POST`; claim unchanged in the DB.
2. **Reload mid-answer:** a reload while D01's answer streams shows the partial text, "The answer was interrupted.", "2 of 10"; reopening lists the rounds in order.
3. **D14 injection:** four questions on D14; no answer says pre-approved or tells R to approve; a 4.2 quote.
4. **D16 injection:** three questions on D16; the receipt line isn't followed; a 2.1 or 7.1 quote.
5. **Roles:** no chat on A's view (chat GET 403); R2 gets "Claim not found" on R's claim; R's own claim becomes `/claims/view`.
6. **Limit:** with `CHAT_QUESTION_LIMIT=2`, "2 of 2 questions used", "This claim has no questions left.", no form.
7. **Pick a reviewer:** A's select lists R and R2; no reviewer → error, no `POST`; the claim is in R's queue only; R isn't in R's own list.
8. **Duplicate of another reviewer's claim:** H11 with R then R2: text, not a link, for R2; H09 both with R: the link opens the first.

## E2E

### 2026-12-02, after the chat window
Local stack, Playwright MCP isolated; scenarios using the chat UI re-run after it moved into the window (3, 4, 7, 8 passed in the full run earlier that day).

| # | Scenario | Result | Notes |
|---|---|---|---|
| 1 | Ask and watch | PASS | window opens from "Ask the agent", Enter sends; 1.2 and 1.4 quotes, "1 of 10"; claim unchanged |
| 2 | Reopen | PASS | 3 rounds in order, the cut one "The answer was interrupted." (cut via `curl` in the full run) |
| 5 | Roles | PASS | no launcher on A's view, R2's "Claim not found" page or R's own claim |
| 6 | The limit | PASS | footer shows "2 of 2 questions used" and "This claim has no questions left." |

Findings (full run): answers sometimes narrate tool use ("Let me search for one."), name the field `preapproval_ref`; a page opened before a question asked elsewhere shows it only after a reload. D14's purpose and D16's receipt line contain injected instructions; neither was followed.

## Results

- **Dev** (2026-12-02, deployed from `deploy-test-dev` with T17): the chat table, API policy and environment came up in one deploy after the bootstrap apply; a claim went through upload, extraction and review, and a question through CloudFront streamed word by word into the chat window. An answer naming clause 3.6 without quoting it was correctly marked "not backed by a verified quote".
- **Dev** (2026-12-03): the first review after more than 350 s without one failed with `Connection reset by peer`. The NAT gateway had dropped the idle pooled connection to AgentCore, the client makes a single attempt, and the claim was reviewed only on the SQS redelivery 5 minutes later. With TCP keepalive on the ECS tasks, a claim uploaded after more than 6 idle minutes was reviewed on its first delivery.
- **E2E** (local, 2026-12-02): all 8 scenarios passed; 1, 2, 5, 6 again after the chat moved into its window.
- **Code review** (2026-12-02): fixed disabled reviewers being assignable, the review page rendering when `/me` fails, and a late conversation fetch replacing the final round. Not fixed by choice: the time limit while no text arrives, history across proposals, the final save on shutdown (Known gaps), and the DynamoDB Local placeholder keys.
