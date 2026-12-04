import { Loader2Icon } from "lucide-react";
import type { Ref } from "react";

import type { ChatRound } from "@/api/types";
import { formatDateTime } from "@/lib/format";

import { ChatAnswerBlockView } from "../ChatAnswerBlockView/ChatAnswerBlockView";

const ANSWER_STATUS_NOTICES: Partial<Record<ChatRound["answer_status"], string>> = {
  interrupted: "The answer was interrupted.",
  failed: "The answer could not be generated. Ask again.",
};

const ANSWER_QUOTE_STATUS_NOTICES: Partial<Record<NonNullable<ChatRound["answer_quote_status"]>, string>> = {
  unverified: "Some policy statements in this answer are not backed by a verified quote.",
  unquoted: "This answer quotes no policy clause.",
};

export function ChatRoundItem({ round, ref }: { round: ChatRound; ref?: Ref<HTMLLIElement> }) {
  const isStreaming = round.answer_status === "streaming";
  const statusNotice = ANSWER_STATUS_NOTICES[round.answer_status];
  const quoteStatusNotice =
    !isStreaming && round.answer_quote_status ? ANSWER_QUOTE_STATUS_NOTICES[round.answer_quote_status] : undefined;
  return (
    <li ref={ref} className="flex scroll-mt-14 flex-col gap-2 rounded-lg border p-3 text-sm">
      <div className="flex flex-col gap-0.5 border-b pb-2">
        <span className="text-muted-foreground text-xs">Asked {formatDateTime(round.asked_at)}</span>
        <p className="font-medium whitespace-pre-wrap">{round.question_text}</p>
      </div>
      {round.answer_blocks.map((block, index) => (
        <ChatAnswerBlockView key={index} block={block} />
      ))}
      {isStreaming && (
        <p role="status" className="text-muted-foreground flex items-center gap-2">
          <Loader2Icon className="size-4 animate-spin" aria-hidden />
          Answering…
        </p>
      )}
      {statusNotice && <p className="text-muted-foreground">{statusNotice}</p>}
      {quoteStatusNotice && <p className="text-amber-800 dark:text-amber-200">{quoteStatusNotice}</p>}
    </li>
  );
}
