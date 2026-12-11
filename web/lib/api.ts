// Pregledač zove API direktno (CORS je podešen u backendu): jedan krug razgovora sa lokalnim
// modelom traje i više od minut, a Next rewrite proxy ima kraći timeout.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type Service = {
  id: number;
  name: string;
  description: string | null;
  duration_minutes: number;
  price_eur: number;
};

export type Booking = {
  booking_reference: string;
  status: "held" | "confirmed" | "cancelled" | "completed" | "no_show";
  service: string | null;
  barber: string | null;
  start_at: string;
  ends_at: string;
  price_eur: number;
};

export type Slot = { barber_id: number; barber: string; start_at: string; ends_at: string };

export type Barber = { id: number; name: string };

export type Card =
  | { type: "services"; services: Service[] }
  | { type: "barbers"; barbers: Barber[] }
  | { type: "slots"; slots: Slot[] }
  | { type: "confirm"; booking: Booking; expires_at: string | null }
  | { type: "booked"; booking: Booking; manage_url?: string }
  | { type: "cancelled"; booking: Booking };

export type ChatResponse = { reply: string; cards: Card[] };

export type ManagedBooking = Booking & {
  customer_name: string | null;
  can_change: boolean;
  cutoff_minutes: number;
  manage_url?: string;
};

export type WaitlistOffer = Booking & { customer_name: string | null; expires_at: string };

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
  } catch {
    throw new ApiError(0, "Server trenutno nije dostupan. Pokušajte ponovo.");
  }
  if (!response.ok) {
    let detail = "Došlo je do greške. Pokušajte ponovo.";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = body.detail;
      // Pydantic greške validacije dolaze kao lista; dovoljno je imenovati prvo sporno polje.
      else if (Array.isArray(body.detail)) detail = `Proverite unos: ${body.detail[0]?.loc?.at(-1) ?? "podaci"}.`;
    } catch {
      // telo nije JSON: ostaje opšta poruka
    }
    throw new ApiError(response.status, detail);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export const api = {
  services: () => request<{ services: Service[] }>("/services", { cache: "no-store" }),
  barbers: (serviceId: number) =>
    request<{ barbers: Barber[] }>(`/services/${serviceId}/barbers`, { cache: "no-store" }),
  chat: (sessionId: string, message: string) =>
    request<ChatResponse>("/chat", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId, message }),
    }),
  offer: (token: string) => request<WaitlistOffer>(`/waitlist/${encodeURIComponent(token)}`),
  acceptOffer: (token: string) =>
    request<ManagedBooking>(`/waitlist/${encodeURIComponent(token)}/accept`, { method: "POST" }),
  booking: (token: string) => request<ManagedBooking>(`/manage/${encodeURIComponent(token)}`),
  slots: (token: string) =>
    request<{ slots: Slot[] }>(`/manage/${encodeURIComponent(token)}/slots`),
  cancel: (token: string) =>
    request<ManagedBooking>(`/manage/${encodeURIComponent(token)}/cancel`, { method: "POST" }),
  reschedule: (token: string, slot: Slot) =>
    request<ManagedBooking>(`/manage/${encodeURIComponent(token)}/reschedule`, {
      method: "POST",
      body: JSON.stringify({ start_at: slot.start_at, barber_id: slot.barber_id }),
    }),
};
