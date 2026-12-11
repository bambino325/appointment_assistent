"use client";

import { useRouter } from "next/navigation";
import { Lang, LANG_COOKIE, LANGS } from "@/lib/i18n";

// Osvežavanje strane čuva stanje klijentskih komponenti (npr. započet razgovor).
export default function LanguageSwitch({ lang }: { lang: Lang }) {
  const router = useRouter();
  const choose = (next: Lang) => {
    document.cookie = `${LANG_COOKIE}=${next}; path=/; max-age=31536000; samesite=lax`;
    router.refresh();
  };
  return (
    <div className="lang-switch" role="group" aria-label="Jezik / Language">
      {LANGS.map((l) => (
        <button key={l} type="button" aria-pressed={l === lang} onClick={() => choose(l)}>
          {l.toUpperCase()}
        </button>
      ))}
    </div>
  );
}
