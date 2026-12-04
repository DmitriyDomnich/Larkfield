import { HttpResponse } from "msw";
import { describe, expect, it } from "vitest";

import { ApiError } from "@/api/errors";
import {
  CLAIM_ID,
  formatServerSentEvent,
  makeChatRound,
  makeEventStreamResponse,
  makeLiveEventStream,
} from "@/test/fixtures";
import { TEST_ACCESS_TOKEN } from "@/test/env";
import { http, server } from "@/test/server";

import { streamQuestion, type ChatStreamEvent } from "./streamQuestion";

const QUESTION_ROUND = makeChatRound({ answer_blocks: [], answer_status: "streaming", answer_quote_status: null });
const QUOTE_BLOCK = { type: "quote", clause_id: "3.1", quote: "Client meals are reimbursable up to EUR 80 per person." };

async function collectEvents(events: AsyncIterable<ChatStreamEvent>): Promise<ChatStreamEvent[]> {
  const collected: ChatStreamEvent[] = [];
  for await (const event of events) collected.push(event);
  return collected;
}

describe("streamQuestion", () => {
  it("posts the question with the token and yields each event in order", async () => {
    const requests: Request[] = [];
    const finalRound = makeChatRound();
    server.use(
      http.post("/claims/{claim_id}/chat/questions", async ({ request, response }) => {
        requests.push(request.clone());
        return response.untyped(
          makeEventStreamResponse([
            formatServerSentEvent("question", QUESTION_ROUND),
            formatServerSentEvent("text", { type: "text", text: "Client meals " }),
            formatServerSentEvent("quote", QUOTE_BLOCK),
            formatServerSentEvent("done", finalRound),
          ]),
        );
      }),
    );

    const events = await collectEvents(streamQuestion(CLAIM_ID, "Why?"));

    expect(events).toEqual([
      { name: "question", round: QUESTION_ROUND },
      { name: "text", block: { type: "text", text: "Client meals " } },
      { name: "quote", block: QUOTE_BLOCK },
      { name: "done", round: finalRound },
    ]);
    expect(new URL(requests[0].url).pathname).toBe(`/claims/${CLAIM_ID}/chat/questions`);
    expect(requests[0].headers.get("Authorization")).toBe(`Bearer ${TEST_ACCESS_TOKEN}`);
    expect(await requests[0].json()).toEqual({ question_text: "Why?" });
  });

  it("joins events split across chunks and skips keep-alive pings", async () => {
    const stream = makeLiveEventStream();
    server.use(
      http.post("/claims/{claim_id}/chat/questions", ({ response }) => response.untyped(stream.response)),
    );
    const textEvent = formatServerSentEvent("text", { type: "text", text: "a\nb" });
    const events: ChatStreamEvent[] = [];
    const reading = (async () => {
      for await (const event of streamQuestion(CLAIM_ID, "Why?")) events.push(event);
    })();

    // each chunk waits for the reader, so it arrives on its own
    for (const chunk of [": ping\n\n", textEvent.slice(0, 9), textEvent.slice(9, 20), `${textEvent.slice(20)}: ping\r\n\r\n`]) {
      stream.sendChunk(chunk);
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
    stream.closeStream();
    await reading;

    expect(events).toEqual([{ name: "text", block: { type: "text", text: "a\nb" } }]);
  });

  it("throws the API's detail when the question is refused", async () => {
    server.use(
      http.post("/claims/{claim_id}/chat/questions", ({ response }) =>
        response.untyped(HttpResponse.json({ detail: "This claim has no questions left." }, { status: 409 })),
      ),
    );

    const error = await collectEvents(streamQuestion(CLAIM_ID, "Why?")).catch((caught: unknown) => caught);

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 409, detail: "This claim has no questions left." });
  });

  it("ends without done when the stream is cut", async () => {
    server.use(
      http.post("/claims/{claim_id}/chat/questions", ({ response }) =>
        response.untyped(
          makeEventStreamResponse([
            formatServerSentEvent("question", QUESTION_ROUND),
            formatServerSentEvent("text", { type: "text", text: "Client" }).slice(0, 30),
          ]),
        ),
      ),
    );

    const events = await collectEvents(streamQuestion(CLAIM_ID, "Why?"));

    expect(events).toEqual([{ name: "question", round: QUESTION_ROUND }]);
  });
});
