"use client";

import type { ReactNode } from "react";
import { PROMPT_EVENT } from "./ChatWidget";

function scrollToChat() {
  document.getElementById("booking-chat")?.scrollIntoView({ behavior: "smooth", block: "center" });
  document.querySelector<HTMLInputElement>("#booking-chat input")?.focus({ preventScroll: true });
}

type Props = { className: string; children: ReactNode; prompt?: string };

// Dugme koje vodi do chata; sa `prompt` odmah šalje poruku asistentu.
export default function ScrollToChat({ className, children, prompt }: Props) {
  return (
    <button
      type="button"
      className={className}
      onClick={() => {
        scrollToChat();
        if (prompt) window.dispatchEvent(new CustomEvent(PROMPT_EVENT, { detail: prompt }));
      }}
    >
      {children}
    </button>
  );
}
