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

  it("sends the question on Enter and starts a new line on Shift+Enter", async () => {
    const onAsk = vi.fn();
    render(<ChatQuestionForm isAnswering={false} askError={null} onAsk={onAsk} />);
    const questionBox = screen.getByLabelText("Your question");

    await userEvent.type(questionBox, "Why?{Shift>}{Enter}{/Shift}Which clause?");
    expect(questionBox).toHaveValue("Why?\nWhich clause?");
    expect(onAsk).not.toHaveBeenCalled();

    await userEvent.type(questionBox, "{Enter}");
    expect(onAsk).toHaveBeenCalledExactlyOnceWith("Why?\nWhich clause?", expect.any(Function));
    expect(questionBox).toHaveValue("");
  });

  it("doesn't send on Enter while an answer streams", async () => {
    const onAsk = vi.fn();
    render(<ChatQuestionForm isAnswering askError={null} onAsk={onAsk} />);
    const questionBox = screen.getByLabelText("Your question");

    await userEvent.type(questionBox, "Why?{Enter}");

    expect(onAsk).not.toHaveBeenCalled();
    expect(questionBox).toHaveValue("Why?");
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
