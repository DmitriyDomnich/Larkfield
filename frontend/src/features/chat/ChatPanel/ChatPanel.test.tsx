import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { HttpResponse } from "msw";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ChatRound } from "@/api/types";
import {
  CLAIM_ID,
  formatServerSentEvent,
  makeChatRound,
  makeEventStreamResponse,
  makeLiveEventStream,
  mockChatConversation,
} from "@/test/fixtures";
import { renderWithClient } from "@/test/render";
import { http, server } from "@/test/server";

import { ChatPanel } from "./ChatPanel";

const QUOTE = "Client meals are reimbursable up to EUR 80 per person.";

function makeAskedRound(changes: Partial<ChatRound> = {}): ChatRound {
  return makeChatRound({ answer_blocks: [], answer_status: "streaming", answer_quote_status: null, ...changes });
}

function mockConversationResponses(...conversations: { questions_used: number; rounds: ChatRound[] }[]) {
  let call = 0;
  server.use(
    http.get("/claims/{claim_id}/chat", ({ response }) => {
      const conversation = conversations[Math.min(call, conversations.length - 1)];
      call += 1;
      return response(200).json({ question_limit: 10, ...conversation });
    }),
  );
  return () => call;
}

function mockQuestionStream(createResponse: () => Response) {
  const bodies: unknown[] = [];
  server.use(
    http.post("/claims/{claim_id}/chat/questions", async ({ request, response }) => {
      bodies.push(await request.json());
      return response.untyped(createResponse());
    }),
  );
  return bodies;
}

async function askQuestion(questionText: string) {
  const user = userEvent.setup();
  await user.type(await screen.findByLabelText("Your question"), questionText);
  await user.click(screen.getByRole("button", { name: "Ask" }));
}

describe("ChatPanel", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows the earlier conversation in order with its quotes and the questions used", async () => {
    mockChatConversation([
      makeChatRound({ number: 1, question_text: "Why?" }),
      makeChatRound({
        number: 2,
        question_text: "Which clause applies to the total?",
        answer_blocks: [{ type: "text", text: "Clause 3.1 sets the limit." }],
      }),
    ]);

    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    const questions = await screen.findAllByText(/^(Why\?|Which clause applies to the total\?)$/);
    expect(questions.map((question) => question.textContent)).toEqual([
      "Why?",
      "Which clause applies to the total?",
    ]);
    expect(screen.getByText("Clause 3.1")).toBeInTheDocument();
    expect(screen.getByText(QUOTE).tagName).toBe("BLOCKQUOTE");
    expect(screen.getByText("Clause 3.1 sets the limit.")).toBeInTheDocument();
    expect(screen.getByText("2 of 10 questions used")).toBeInTheDocument();
  });

  it("scrolls the new question into view once, not on every piece of its answer", async () => {
    const scrollIntoView = vi.spyOn(Element.prototype, "scrollIntoView");
    const stream = makeLiveEventStream();
    mockQuestionStream(() => stream.response);
    mockConversationResponses({ questions_used: 1, rounds: [makeChatRound({ number: 1, question_text: "Earlier?" })] });
    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    await askQuestion("Why?");
    act(() => stream.sendEvent("question", makeAskedRound({ number: 2, question_text: "Why?" })));
    const askedRound = (await screen.findByText("Why?")).closest("li");
    act(() => stream.sendEvent("text", { type: "text", text: "Client meals are covered." }));
    await screen.findByText("Client meals are covered.");

    expect(scrollIntoView).toHaveBeenCalledOnce();
    expect(scrollIntoView.mock.contexts[0]).toBe(askedRound);
    expect(scrollIntoView).toHaveBeenCalledWith({ block: "start", behavior: "smooth" });
  });

  it("shows the answer while it is generated, then the final round without a refetch", async () => {
    const stream = makeLiveEventStream();
    const bodies = mockQuestionStream(() => stream.response);
    const conversationFetches = mockConversationResponses({ questions_used: 0, rounds: [] });
    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    await askQuestion("  Why?  ");
    act(() => stream.sendEvent("question", makeAskedRound()));
    expect(await screen.findByText("Why?")).toBeInTheDocument();
    expect(screen.getByText("1 of 10 questions used")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Answering…");
    expect(screen.getByLabelText("Your question")).toHaveValue("");
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();

    act(() => stream.sendEvent("text", { type: "text", text: "Client meals are " }));
    expect(await screen.findByText("Client meals are")).toBeInTheDocument();
    act(() => stream.sendEvent("text", { type: "text", text: "covered.\n" }));
    expect(await screen.findByText("Client meals are covered.")).toBeInTheDocument();
    act(() => stream.sendEvent("quote", { type: "quote", clause_id: "3.1", quote: QUOTE }));
    expect(await screen.findByText(QUOTE)).toBeInTheDocument();
    expect(screen.getByText("Clause 3.1")).toBeInTheDocument();

    act(() => {
      stream.sendEvent("done", makeChatRound({
        answer_blocks: [
          { type: "text", text: "Client meals are covered.\n" },
          { type: "quote", clause_id: "3.1", quote: QUOTE },
        ],
      }));
      stream.closeStream();
    });

    await waitFor(() => expect(screen.queryByText("Answering…")).not.toBeInTheDocument());
    expect(await screen.findByRole("button", { name: "Ask" })).toBeEnabled();
    expect(screen.getByText("Client meals are covered.")).toBeInTheDocument();
    expect(screen.getByText("1 of 10 questions used")).toBeInTheDocument();
    expect(screen.queryByText(/not backed by a verified quote|quotes no policy clause/)).not.toBeInTheDocument();
    expect(bodies).toEqual([{ question_text: "Why?" }]);
    expect(conversationFetches()).toBe(1);
  });

  it("keeps the final round when a conversation fetch started during the answer ends later", async () => {
    const stream = makeLiveEventStream();
    mockQuestionStream(() => stream.response);
    let releaseSlowFetch = () => {};
    let conversationFetches = 0;
    server.use(
      http.get("/claims/{claim_id}/chat", async ({ response }) => {
        conversationFetches += 1;
        if (conversationFetches === 1) return response(200).json({ question_limit: 10, questions_used: 0, rounds: [] });
        await new Promise<void>((resolve) => (releaseSlowFetch = resolve));
        return response(200).json({ question_limit: 10, questions_used: 1, rounds: [makeAskedRound()] });
      }),
    );
    const { queryClient } = renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    await askQuestion("Why?");
    act(() => stream.sendEvent("question", makeAskedRound()));
    await screen.findByText("Why?");
    void queryClient.refetchQueries({ queryKey: ["claims", CLAIM_ID, "chat"] });
    await waitFor(() => expect(conversationFetches).toBe(2));
    act(() => {
      stream.sendEvent("done", makeChatRound({ answer_blocks: [{ type: "text", text: "Client meals are covered." }] }));
      stream.closeStream();
    });
    expect(await screen.findByText("Client meals are covered.")).toBeInTheDocument();

    act(() => releaseSlowFetch());
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(screen.queryByText("Answering…")).not.toBeInTheDocument();
    expect(screen.getByText("Client meals are covered.")).toBeInTheDocument();
  });

  it("refetches the conversation once when the stream ends without done", async () => {
    mockQuestionStream(() =>
      makeEventStreamResponse([
        formatServerSentEvent("question", makeAskedRound()),
        formatServerSentEvent("text", { type: "text", text: "Client meals" }),
      ]),
    );
    const interrupted = makeChatRound({
      answer_blocks: [{ type: "text", text: "Client meals" }],
      answer_status: "interrupted",
      answer_quote_status: "unquoted",
    });
    const conversationFetches = mockConversationResponses(
      { questions_used: 0, rounds: [] },
      { questions_used: 1, rounds: [interrupted] },
    );
    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    await askQuestion("Why?");

    expect(await screen.findByText("The answer was interrupted.")).toBeInTheDocument();
    expect(screen.getByText("Client meals")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(conversationFetches()).toBe(2);
  });

  it("refetches every 3 s while a stored answer is still streaming, then stops", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const conversationFetches = mockConversationResponses(
      { questions_used: 1, rounds: [makeAskedRound({ answer_blocks: [{ type: "text", text: "Client" }] })] },
      { questions_used: 1, rounds: [makeChatRound()] },
    );
    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);
    expect(await screen.findByText("Answering…")).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(3000));

    expect(await screen.findByText(QUOTE)).toBeInTheDocument();
    expect(screen.queryByText("Answering…")).not.toBeInTheDocument();
    await act(() => vi.advanceTimersByTimeAsync(9000));
    expect(conversationFetches()).toBe(2);
  });

  it("pauses polling while this tab streams an answer", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const stream = makeLiveEventStream();
    mockQuestionStream(() => stream.response);
    const otherTabRound = makeAskedRound({ number: 1, question_text: "Asked in another tab" });
    const conversationFetches = mockConversationResponses({ questions_used: 1, rounds: [otherTabRound] });
    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);
    await askQuestion("Why?");
    act(() => stream.sendEvent("question", makeAskedRound({ number: 2 })));
    expect(await screen.findByText("2 of 10 questions used")).toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(9000));

    expect(conversationFetches()).toBe(1);
    act(() => stream.closeStream());
    await waitFor(() => expect(conversationFetches()).toBe(2));
  });

  it("offers no form once the claim has no questions left", async () => {
    const asked = mockQuestionStream(() => makeEventStreamResponse([]));
    mockChatConversation([makeChatRound({ number: 1 }), makeChatRound({ number: 2 })], 2);

    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    expect(await screen.findByText("2 of 2 questions used")).toBeInTheDocument();
    expect(screen.getByText("This claim has no questions left.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
    expect(asked).toEqual([]);
  });

  it("shows the refusal, keeps the question and reloads the conversation on a 409", async () => {
    server.use(
      http.post("/claims/{claim_id}/chat/questions", ({ response }) =>
        response.untyped(HttpResponse.json({ detail: "This claim has no questions left." }, { status: 409 })),
      ),
    );
    const conversationFetches = mockConversationResponses({ questions_used: 9, rounds: [] });
    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk />);

    await askQuestion("Why?");

    expect(await screen.findByRole("alert")).toHaveTextContent("This claim has no questions left.");
    expect(screen.getByLabelText("Your question")).toHaveValue("Why?");
    await waitFor(() => expect(conversationFetches()).toBe(2));
  });

  it("shows the conversation without a form when the claim is not open for questions", async () => {
    mockChatConversation([makeChatRound()]);

    renderWithClient(<ChatPanel claimId={CLAIM_ID} canAsk={false} />);

    expect(await screen.findByText("Questions can be asked while the claim is in review.")).toBeInTheDocument();
    expect(screen.getByText("Why?")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your question")).not.toBeInTheDocument();
  });
});
