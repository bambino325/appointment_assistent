import type { ReactNode } from "react";
import "./globals.css";

export const metadata = {
  title: "The Cut - frizerski salon",
  description: "Zakažite šišanje ili brijanje brade uz pomoć AI asistenta.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="sr">
      <body>{children}</body>
    </html>
  );
}
