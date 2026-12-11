import type { Lang } from "@/lib/i18n";

const TIME_ZONE = "Europe/Belgrade"; // vreme salona, bez obzira na zonu pregledača

const formatters = (options: Intl.DateTimeFormatOptions): Record<Lang, Intl.DateTimeFormat> => ({
  sr: new Intl.DateTimeFormat("sr-Latn-RS", { ...options, timeZone: TIME_ZONE }),
  en: new Intl.DateTimeFormat("en-GB", { ...options, timeZone: TIME_ZONE }),
});

const dayFormat = formatters({ weekday: "long", day: "numeric", month: "long" });
const shortDayFormat = formatters({ weekday: "short", day: "numeric", month: "short" });
const timeFormat = formatters({ hour: "2-digit", minute: "2-digit", hour12: false });

export const formatDay = (iso: string, lang: Lang = "sr") => dayFormat[lang].format(new Date(iso));
export const formatShortDay = (iso: string, lang: Lang = "sr") => shortDayFormat[lang].format(new Date(iso));
export const formatTime = (iso: string) => timeFormat.sr.format(new Date(iso));
export const formatWhen = (iso: string, lang: Lang = "sr") =>
  `${formatDay(iso, lang)} ${lang === "en" ? "at" : "u"} ${formatTime(iso)}`;

// Dan u salonu kao ključ za grupisanje (YYYY-MM-DD).
export const dayKey = (iso: string) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE }).format(new Date(iso));

export const formatPrice = (eur: number) => `€${Number.isInteger(eur) ? eur : eur.toFixed(2)}`;

// Seed usluge imaju engleske nazive. Nepoznat naziv ostaje kakav jeste.
const SERVICE_LABELS: Record<string, { name: string; photo: string; photoEn: string }> = {
  Haircut: { name: "Šišanje", photo: "Klasično šišanje", photoEn: "Classic haircut" },
  "Beard Trim": { name: "Brada", photo: "Oblikovanje brade", photoEn: "Beard shaping" },
  "Haircut + Beard": { name: "Šišanje + brada", photo: "Kompletan izgled", photoEn: "The full look" },
};

export const serviceName = (name: string | null, lang: Lang = "sr") =>
  (lang === "sr" && name && SERVICE_LABELS[name]?.name) || name || "";
export const servicePhoto = (name: string, lang: Lang = "sr") =>
  SERVICE_LABELS[name]?.[lang === "en" ? "photoEn" : "photo"] ?? name;
