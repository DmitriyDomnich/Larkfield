import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import type { ChatAnswerBlock, ChatRound } from "@/api/types";

export type ChatStreamEvent =
  | { name: "question"; round: ChatRound }
  | { name: "done"; round: ChatRound }
  | { name: "text"; block: ChatAnswerBlock }
  | { name: "quote"; block: ChatAnswerBlock };

type ServerSentEvent = { name: string; data: string };

const EVENT_SEPARATOR = "\n\n";

export async function* streamQuestion(
  claimId: string,
  questionText: string,
): AsyncGenerator<ChatStreamEvent> {
  const body = await unwrap(
    api.POST("/claims/{claim_id}/chat/questions", {
      params: { path: { claim_id: claimId } },
      body: { question_text: questionText },
      parseAs: "stream",
    }),
  );
  if (!body) return;
  for await (const { name, data } of readServerSentEvents(body)) {
    const payload: unknown = JSON.parse(data);
    if (name === "question" || name === "done") {
      yield { name, round: payload as ChatRound };
    } else if (name === "text" || name === "quote") {
      yield { name, block: payload as ChatAnswerBlock };
    }
  }
}

async function* readServerSentEvents(
  stream: ReadableStream<Uint8Array>,
): AsyncGenerator<ServerSentEvent> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, { stream: true }).replace(/\r\n?/g, "\n");
      let separatorAt = buffer.indexOf(EVENT_SEPARATOR);
      while (separatorAt >= 0) {
        const event = parseServerSentEvent(buffer.slice(0, separatorAt));
        buffer = buffer.slice(separatorAt + EVENT_SEPARATOR.length);
        if (event) yield event;
        separatorAt = buffer.indexOf(EVENT_SEPARATOR);
      }
    }
  } finally {
    reader.releaseLock();
  }
}

function parseServerSentEvent(rawEvent: string): ServerSentEvent | null {
  let name = "message";
  const dataLines: string[] = [];
  for (const line of rawEvent.split("\n")) {
    if (line.startsWith(":")) continue;
    const colonAt = line.indexOf(":");
    const field = colonAt < 0 ? line : line.slice(0, colonAt);
    const value = colonAt < 0 ? "" : line.slice(colonAt + 1).replace(/^ /, "");
    if (field === "event") name = value;
    if (field === "data") dataLines.push(value);
  }
  return dataLines.length > 0 ? { name, data: dataLines.join("\n") } : null;
}
