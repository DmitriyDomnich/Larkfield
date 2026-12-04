"use client";

import { MessageCircle, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";

import { ChatPanel } from "../ChatPanel/ChatPanel";

type ChatLauncherProps = {
  claimId: string;
  canAsk: boolean;
};

export function ChatLauncher({ claimId, canAsk }: ChatLauncherProps) {
  const [isChatOpen, setIsChatOpen] = useState(false);
  const chatWindowId = useId();
  const chatHeadingId = useId();
  const chatWindowRef = useRef<HTMLDivElement>(null);
  const launcherRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const chatWindow = chatWindowRef.current;
    if (!isChatOpen || !chatWindow) return;
    chatWindow.scrollTop = chatWindow.scrollHeight;
    chatWindow.focus();
  }, [isChatOpen]);

  function closeChat() {
    setIsChatOpen(false);
    launcherRef.current?.focus();
  }

  return (
    <>
      <div
        ref={chatWindowRef}
        id={chatWindowId}
        role="dialog"
        aria-labelledby={chatHeadingId}
        tabIndex={-1}
        hidden={!isChatOpen}
        onKeyDown={(event) => event.key === "Escape" && closeChat()}
        className="bg-background fixed right-4 bottom-20 z-40 max-h-[min(36rem,calc(100dvh-7rem))] w-[min(28rem,calc(100vw-2rem))] overflow-y-auto rounded-xl border shadow-lg outline-none"
      >
        <div className="bg-background sticky top-0 z-10 flex items-center justify-between gap-2 border-b px-4 py-2">
          <h2 id={chatHeadingId} className="font-medium">
            Ask about this proposal
          </h2>
          <Button variant="ghost" size="icon-sm" aria-label="Close chat" onClick={closeChat}>
            <X />
          </Button>
        </div>
        <ChatPanel claimId={claimId} canAsk={canAsk} />
      </div>
      <Button
        ref={launcherRef}
        aria-expanded={isChatOpen}
        aria-controls={chatWindowId}
        className="fixed right-4 bottom-4 z-40 h-11 rounded-full px-4 shadow-lg"
        onClick={() => setIsChatOpen((wasOpen) => !wasOpen)}
      >
        <MessageCircle data-icon="inline-start" />
        Ask the agent
      </Button>
    </>
  );
}
