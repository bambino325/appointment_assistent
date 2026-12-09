import type { ReactNode } from "react";

export const metadata = {
  title: "The Cut",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="sr">
      <body>{children}</body>
    </html>
  );
}
