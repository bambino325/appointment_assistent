import type { ReactNode } from "react";
import { dict } from "@/lib/i18n";
import { getLang } from "@/lib/lang";
import "./globals.css";

export async function generateMetadata() {
  const { title, description } = dict(await getLang()).meta;
  return { title, description };
}

export default async function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang={await getLang()}>
      <body>{children}</body>
    </html>
  );
}
