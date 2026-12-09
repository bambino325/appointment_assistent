const TIME_ZONE = "Europe/Belgrade"; // vreme salona, bez obzira na zonu pregledača

const dayFormat = new Intl.DateTimeFormat("sr-Latn-RS", {
  weekday: "long",
  day: "numeric",
  month: "long",
  timeZone: TIME_ZONE,
});
const shortDayFormat = new Intl.DateTimeFormat("sr-Latn-RS", {
  weekday: "short",
  day: "numeric",
  month: "short",
  timeZone: TIME_ZONE,
});
const timeFormat = new Intl.DateTimeFormat("sr-Latn-RS", {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
  timeZone: TIME_ZONE,
});

export const formatDay = (iso: string) => dayFormat.format(new Date(iso));
export const formatShortDay = (iso: string) => shortDayFormat.format(new Date(iso));
export const formatTime = (iso: string) => timeFormat.format(new Date(iso));
export const formatWhen = (iso: string) => `${formatDay(iso)} u ${formatTime(iso)}`;

// Dan u salonu kao ključ za grupisanje (YYYY-MM-DD).
export const dayKey = (iso: string) =>
  new Intl.DateTimeFormat("en-CA", { timeZone: TIME_ZONE }).format(new Date(iso));

export const formatPrice = (eur: number) => `€${Number.isInteger(eur) ? eur : eur.toFixed(2)}`;

// Seed usluge imaju engleske nazive; sajt je na srpskom. Nepoznat naziv ostaje kakav jeste.
const SERVICE_LABELS: Record<string, { name: string; photo: string }> = {
  Haircut: { name: "Šišanje", photo: "Klasično šišanje" },
  "Beard Trim": { name: "Brada", photo: "Oblikovanje brade" },
  "Haircut + Beard": { name: "Šišanje + brada", photo: "Kompletan izgled" },
};

export const serviceName = (name: string | null) =>
  (name && SERVICE_LABELS[name]?.name) || name || "";
export const servicePhoto = (name: string) => SERVICE_LABELS[name]?.photo ?? name;
