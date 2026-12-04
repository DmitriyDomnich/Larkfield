import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { ApiError } from "@/api/errors";
import type { ChatConversationRead, ChatRound } from "@/api/types";
import { claimQueryKeys } from "@/features/claims/hooks/claimQueryKeys";

import { addAnswerBlock, mergeChatRoundIntoConversation } from "../chatRounds";
import { streamQuestion } from "../streamQuestion";

export function useAskChatQuestion(claimId: string) {
  const queryClient = useQueryClient();
  const [liveRound, setLiveRound] = useState<ChatRound | null>(null);
  const conversationKey = claimQueryKeys.chat(claimId);

  const mutation = useMutation({
    mutationFn: async (questionText: string) => {
      let finalRound: ChatRound | null = null;
      let isQuestionStored = false;
      try {
        for await (const event of streamQuestion(claimId, questionText)) {
          if (event.name === "question") {
            isQuestionStored = true;
            setLiveRound(event.round);
          } else if (event.name === "done") {
            finalRound = event.round;
          } else {
            const { block } = event;
            setLiveRound((round) => round && addAnswerBlock(round, block));
          }
        }
      } catch (error) {
        // once the question is stored, a cut stream is shown by the stored round, not as an error
        if (!isQuestionStored) throw error;
      }
      return finalRound;
    },
    onSuccess: async (finalRound) => {
      if (finalRound) {
        await queryClient.cancelQueries({ queryKey: conversationKey });
        queryClient.setQueryData<ChatConversationRead>(
          conversationKey,
          (conversation) => conversation && mergeChatRoundIntoConversation(conversation, finalRound),
        );
      } else {
        await queryClient.invalidateQueries({ queryKey: conversationKey });
      }
    },
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) {
        await queryClient.invalidateQueries({ queryKey: conversationKey });
      }
    },
    onSettled: () => setLiveRound(null),
  });

  return {
    askQuestion: mutation.mutate,
    isAnswering: mutation.isPending,
    askError: mutation.error,
    liveRound,
  };
}
