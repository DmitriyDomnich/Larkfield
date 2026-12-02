"use client";

import { SendHorizontal } from "lucide-react";
import { useState, type KeyboardEvent, type SubmitEvent } from "react";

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

  function handleQuestionKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
    event.preventDefault();
    if (!isAnswering) event.currentTarget.form?.requestSubmit();
  }

  return (
    <form noValidate onSubmit={handleSubmit} className="flex flex-col gap-2">
      <Label htmlFor="chat-question">Your question</Label>
      <Textarea
        id="chat-question"
        value={questionText}
        maxLength={MAX_QUESTION_LENGTH}
        onChange={(event) => setQuestionText(event.target.value)}
        onKeyDown={handleQuestionKeyDown}
        placeholder="Why does the agent propose this?"
      />
      <FormError message={questionProblem ?? (askError ? getErrorMessage(askError) : null)} />
      <Button type="submit" size="lg" className="w-auto self-end" disabled={isAnswering}>
        Ask
        <SendHorizontal data-icon="inline-end" />
      </Button>
    </form>
  );
}
