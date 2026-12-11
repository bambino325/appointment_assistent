// Samo za server komponente: jezik iz kolačića koji postavlja prekidač u zaglavlju.
import { cookies } from "next/headers";
import { Lang, LANG_COOKIE } from "@/lib/i18n";

export async function getLang(): Promise<Lang> {
  return (await cookies()).get(LANG_COOKIE)?.value === "en" ? "en" : "sr";
}
