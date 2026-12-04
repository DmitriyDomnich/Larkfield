import type { ChatAnswerBlock, ChatConversationRead, ChatRound } from "@/api/types";

export function addAnswerBlock(round: ChatRound, block: ChatAnswerBlock): ChatRound {
  const blocks = round.answer_blocks;
  const last = blocks.at(-1);
  if (last?.type === "text" && block.type === "text") {
    return { ...round, answer_blocks: [...blocks.slice(0, -1), { ...last, text: last.text + block.text }] };
  }
  return { ...round, answer_blocks: [...blocks, block] };
}

export function mergeChatRound(rounds: ChatRound[], round: ChatRound): ChatRound[] {
  const others = rounds.filter(({ number }) => number !== round.number);
  return [...others, round].sort((first, second) => first.number - second.number);
}

export function mergeChatRoundIntoConversation(
  conversation: ChatConversationRead,
  round: ChatRound,
): ChatConversationRead {
  return {
    ...conversation,
    questions_used: Math.max(conversation.questions_used, round.number),
    rounds: mergeChatRound(conversation.rounds, round),
  };
}

export function hasStreamingRound(conversation: ChatConversationRead | undefined): boolean {
  return conversation?.rounds.some(({ answer_status }) => answer_status === "streaming") ?? false;
}
