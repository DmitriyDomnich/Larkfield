import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { CLAIM_ID, makeChatRound, makeLiveEventStream, mockChatConversation } from "@/test/fixtures";
import { renderWithClient } from "@/test/render";
import { http, server } from "@/test/server";

import { ChatLauncher } from "./ChatLauncher";

const CHAT_HEADING = { name: "Ask about this proposal" };

async function openChat() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Ask the agent" }));
  return user;
}

describe("ChatLauncher", () => {
  it("starts closed with only the button in the corner", async () => {
    mockChatConversation([makeChatRound()]);

    renderWithClient(<ChatLauncher claimId={CLAIM_ID} canAsk />);

    const launcher = await screen.findByRole("button", { name: "Ask the agent" });
    expect(launcher).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", CHAT_HEADING)).not.toBeInTheDocument();
  });

  it("opens the conversation in a window and moves focus into it", async () => {
    mockChatConversation([makeChatRound()]);
    renderWithClient(<ChatLauncher claimId={CLAIM_ID} canAsk />);

    await openChat();

    const chatWindow = screen.getByRole("dialog", CHAT_HEADING);
    expect(chatWindow).toHaveFocus();
    expect(screen.getByRole("button", { name: "Ask the agent" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("heading", CHAT_HEADING)).toBeInTheDocument();
    expect(await screen.findByText("1 of 10 questions used")).toBeInTheDocument();
  });

  it("closes from its close button, Escape or the launcher, and returns focus to the launcher", async () => {
    mockChatConversation([]);
    renderWithClient(<ChatLauncher claimId={CLAIM_ID} canAsk />);
    const launcher = await screen.findByRole("button", { name: "Ask the agent" });

    const user = await openChat();
    await user.click(screen.getByRole("button", { name: "Close chat" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(launcher).toHaveFocus();

    await user.click(launcher);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(launcher).toHaveFocus();

    await user.click(launcher);
    await user.click(launcher);
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("keeps an answer streaming while the window is closed", async () => {
    const stream = makeLiveEventStream();
    server.use(
      http.post("/claims/{claim_id}/chat/questions", ({ response }) => response.untyped(stream.response)),
    );
    mockChatConversation([]);
    renderWithClient(<ChatLauncher claimId={CLAIM_ID} canAsk />);

    const user = await openChat();
    await user.type(await screen.findByLabelText("Your question"), "Why?");
    await user.click(screen.getByRole("button", { name: "Ask" }));
    act(() => stream.sendEvent("question", makeChatRound({ answer_blocks: [], answer_status: "streaming" })));
    act(() => stream.sendEvent("text", { type: "text", text: "Client meals are " }));
    expect(await screen.findByText("Client meals are")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Close chat" }));
    act(() => stream.sendEvent("text", { type: "text", text: "covered." }));
    await user.click(screen.getByRole("button", { name: "Ask the agent" }));

    expect(await screen.findByText("Client meals are covered.")).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("Answering…");
  });
});
