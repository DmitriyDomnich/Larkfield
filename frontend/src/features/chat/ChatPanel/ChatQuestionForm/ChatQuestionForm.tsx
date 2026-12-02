"use client";

import { useState, type SubmitEvent } from "react";

import { getErrorMessage } from "@/api/errors";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { FormError } from "@/components/widgets/FormError/FormError";

const MAX_QUESTION_LENGTH = 500;
const QUESTION_MISSING = "Write a question first.";

type ChatQuestionFormProps = {
  isAnswering: boolean;
  askError: unknown;
  onAsk: (questionText: string, onRefused: () => void) => void;
};

export function ChatQuestionForm({ isAnswering, askError, onAsk }: ChatQuestionFormProps) {
  const [questionText, setQuestionText] = useState("");
  const [questionProblem, setQuestionProblem] = useState<string | null>(null);

  function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    const trimmed = questionText.trim();
    setQuestionProblem(trimmed ? null : QUESTION_MISSING);
    if (!trimmed) return;
    setQuestionText("");
    onAsk(trimmed, () => setQuestionText(trimmed));
  }

  return (
    <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-2">
      <Label htmlFor="chat-question">Your question</Label>
      <Textarea
        id="chat-question"
        value={questionText}
        maxLength={MAX_QUESTION_LENGTH}
        onChange={(event) => setQuestionText(event.target.value)}
        placeholder="Why does the agent propose this?"
      />
      <FormError message={questionProblem ?? (askError ? getErrorMessage(askError) : null)} />
      <Button type="submit" className="self-start" disabled={isAnswering}>
        Ask
      </Button>
    </form>
  );
}
