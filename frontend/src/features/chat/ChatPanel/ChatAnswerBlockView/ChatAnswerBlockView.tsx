import type { ChatAnswerBlock } from "@/api/types";

export function ChatAnswerBlockView({ block }: { block: ChatAnswerBlock }) {
  if (block.type === "quote") {
    return (
      <figure className="flex flex-col gap-1">
        <figcaption className="font-medium">Clause {block.clause_id}</figcaption>
        <blockquote className="border-l-2 pl-3 italic">{block.quote}</blockquote>
      </figure>
    );
  }
  const text = block.text.trim();
  return text ? <p className="whitespace-pre-wrap">{text}</p> : null;
}
