import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import { claimQueryKeys } from "@/features/claims/hooks/claimQueryKeys";
import { POLL_INTERVAL_MS } from "@/features/claims/hooks/useClaim";

import { hasStreamingRound } from "../chatRounds";

export function useChatConversation(claimId: string, isAnswering: boolean) {
  return useQuery({
    queryKey: claimQueryKeys.chat(claimId),
    queryFn: () =>
      unwrap(api.GET("/claims/{claim_id}/chat", { params: { path: { claim_id: claimId } } })),
    refetchInterval: (query) =>
      !isAnswering && hasStreamingRound(query.state.data) ? POLL_INTERVAL_MS : false,
  });
}
