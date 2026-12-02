"use client";

import { QueryState } from "@/components/widgets/QueryState/QueryState";

import { mergeChatRound } from "../chatRounds";
import { useAskChatQuestion } from "../hooks/useAskChatQuestion";
import { useChatConversation } from "../hooks/useChatConversation";
import { ChatQuestionForm } from "./ChatQuestionForm/ChatQuestionForm";
import { ChatRoundItem } from "./ChatRoundItem/ChatRoundItem";

const CHAT_CLOSED = "Questions can be asked while the claim is in review.";
const NO_QUESTIONS_LEFT = "This claim has no questions left.";

type ChatPanelProps = {
  claimId: string;
  canAsk: boolean;
};

export function ChatPanel({ claimId, canAsk }: ChatPanelProps) {
  const chatQuestion = useAskChatQuestion(claimId);
  const conversation = useChatConversation(claimId, chatQuestion.isAnswering);
  return (
    <section className="flex flex-col gap-3">
      <h2 className="font-medium">Ask about this proposal</h2>
      <QueryState query={conversation}>
        {(storedConversation) => {
          const { liveRound } = chatQuestion;
          const rounds = liveRound ? mergeChatRound(storedConversation.rounds, liveRound) : storedConversation.rounds;
          const questionsUsed = Math.max(storedConversation.questions_used, liveRound?.number ?? 0);
          const hasQuestionsLeft = questionsUsed < storedConversation.question_limit;
          return (
            <>
              {rounds.length > 0 && (
                <ol className="flex flex-col gap-3">
                  {rounds.map((round) => (
                    <ChatRoundItem key={round.number} round={round} />
                  ))}
                </ol>
              )}
              <p className="text-muted-foreground text-sm">
                {questionsUsed} of {storedConversation.question_limit} questions used
              </p>
              {!canAsk ? (
                <p className="text-sm">{CHAT_CLOSED}</p>
              ) : !hasQuestionsLeft ? (
                <p className="text-sm">{NO_QUESTIONS_LEFT}</p>
              ) : (
                <ChatQuestionForm
                  isAnswering={chatQuestion.isAnswering}
                  askError={chatQuestion.askError}
                  onAsk={(questionText, onRefused) =>
                    chatQuestion.askQuestion(questionText, { onError: onRefused })
                  }
                />
              )}
            </>
          );
        }}
      </QueryState>
    </section>
  );
}
