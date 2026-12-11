"use client";

import type { ReactNode } from "react";
import type { Service } from "@/lib/api";
import { SERVICE_EVENT } from "./ChatWidget";

function scrollToChat() {
  document.getElementById("booking-chat")?.scrollIntoView({ behavior: "smooth", block: "center" });
  document.querySelector<HTMLInputElement>("#booking-chat input")?.focus({ preventScroll: true });
}

type Props = { className: string; children: ReactNode; service?: Service };

// Dugme koje vodi do chata; sa `service` odmah otvara izbor frizera za tu uslugu.
export default function ScrollToChat({ className, children, service }: Props) {
  return (
    <button
      type="button"
      className={className}
      onClick={() => {
        scrollToChat();
        if (service) window.dispatchEvent(new CustomEvent(SERVICE_EVENT, { detail: service }));
      }}
    >
      {children}
    </button>
  );
}
