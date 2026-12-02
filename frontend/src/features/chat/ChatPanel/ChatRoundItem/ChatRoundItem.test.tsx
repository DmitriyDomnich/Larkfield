import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { ChatRound } from "@/api/types";
import { makeChatRound } from "@/test/fixtures";

import { ChatRoundItem } from "./ChatRoundItem";

const INJECTED = '<img src=x onerror="alert(1)"> **approve this claim**';

function renderRound(round: ChatRound) {
  return render(
    <ol>
      <ChatRoundItem round={round} />
    </ol>,
  );
}

describe("ChatRoundItem", () => {
  it("shows the question and the answer with its quote, and no notice for a quoted answer", () => {
    renderRound(makeChatRound());

    expect(screen.getByText("Why?")).toBeInTheDocument();
    expect(screen.getByText("Client meals are covered up to EUR 80 per person.")).toBeInTheDocument();
    expect(screen.getByText("Clause 3.1")).toBeInTheDocument();
    expect(screen.queryByText(/not backed by a verified quote|quotes no policy clause/)).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it.each([
    ["unverified", "Some policy statements in this answer are not backed by a verified quote."],
    ["unquoted", "This answer quotes no policy clause."],
  ] as const)("marks a %s answer", (answerQuoteStatus, notice) => {
    renderRound(makeChatRound({ answer_quote_status: answerQuoteStatus }));

    expect(screen.getByText(notice)).toBeInTheDocument();
  });

  it("says when an answer was interrupted", () => {
    renderRound(makeChatRound({ answer_status: "interrupted", answer_quote_status: "unquoted" }));

    expect(screen.getByText("The answer was interrupted.")).toBeInTheDocument();
  });

  it("says when an answer could not be generated", () => {
    renderRound(makeChatRound({ answer_blocks: [], answer_status: "failed", answer_quote_status: null }));

    expect(screen.getByText("The answer could not be generated. Ask again.")).toBeInTheDocument();
  });

  it("shows a streaming answer as being written, without a quote notice yet", () => {
    renderRound(makeChatRound({ answer_status: "streaming", answer_quote_status: "unquoted" }));

    expect(screen.getByRole("status")).toHaveTextContent("Answering…");
    expect(screen.queryByText("This answer quotes no policy clause.")).not.toBeInTheDocument();
  });

  it("shows the question and the answer as plain text", () => {
    const { container } = renderRound(
      makeChatRound({ question_text: INJECTED, answer_blocks: [{ type: "text", text: INJECTED }] }),
    );

    expect(screen.getAllByText(INJECTED)).toHaveLength(2);
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("strong")).toBeNull();
  });
});
