import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/api/errors";

import { ChatQuestionForm } from "./ChatQuestionForm";

describe("ChatQuestionForm", () => {
  it("asks for a question before sending one", async () => {
    const onAsk = vi.fn();
    render(<ChatQuestionForm isAnswering={false} askError={null} onAsk={onAsk} />);

    await userEvent.type(screen.getByLabelText("Your question"), "   ");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(screen.getByRole("alert")).toHaveTextContent("Write a question first.");
    expect(onAsk).not.toHaveBeenCalled();
  });

  it("sends the trimmed question, clears the box and puts the question back when refused", async () => {
    const onAsk = vi.fn();
    render(<ChatQuestionForm isAnswering={false} askError={null} onAsk={onAsk} />);

    await userEvent.type(screen.getByLabelText("Your question"), "  Why?  ");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));

    expect(onAsk).toHaveBeenCalledWith("Why?", expect.any(Function));
    expect(screen.getByLabelText("Your question")).toHaveValue("");
    const [[, onRefused]] = onAsk.mock.calls as [[string, () => void]];
    act(() => onRefused());
    expect(screen.getByLabelText("Your question")).toHaveValue("Why?");
  });

  it("shows the API's refusal and disables Ask while an answer streams", () => {
    render(
      <ChatQuestionForm
        isAnswering
        askError={new ApiError(409, "This claim has no questions left.")}
        onAsk={vi.fn()}
      />,
    );

    expect(screen.getByRole("alert")).toHaveTextContent("This claim has no questions left.");
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
  });
});
