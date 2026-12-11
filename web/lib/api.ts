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

// Napredak jednog kruga: koji alat agent koristi i tekst koji pristiže.
export type ChatProgress = { type: "status"; tool: string } | { type: "delta"; text: string } | { type: "reset" };
type ChatEvent =
  | ChatProgress
  | ({ type: "done" } & ChatResponse)
  | { type: "error"; status: number; detail: string };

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
    public code?: string,
  ) {
    super(message);
  }
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await send(path, init);
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

async function send(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
  } catch {
    throw new ApiError(0, "Server trenutno nije dostupan. Pokušajte ponovo.", "offline");
  }
  if (!response.ok) {
    let detail = "Došlo je do greške. Pokušajte ponovo.";
    let code: string | undefined;
    try {
      const body = await response.json();
      if (typeof body.code === "string") code = body.code;
      if (typeof body.detail === "string") detail = body.detail;
      // Pydantic greške validacije dolaze kao lista; dovoljno je imenovati prvo sporno polje.
      else if (Array.isArray(body.detail)) detail = `Proverite unos: ${body.detail[0]?.loc?.at(-1) ?? "podaci"}.`;
    } catch {
      // telo nije JSON: ostaje opšta poruka
    }
    throw new ApiError(response.status, detail, code);
  }
  return response;
}

// NDJSON: jedan događaj po liniji, a poslednji je `done` ili `error`.
async function chatStream(
  sessionId: string,
  message: string,
  onProgress: (event: ChatProgress) => void,
): Promise<ChatResponse> {
  const response = await send("/chat/stream", {
    method: "POST",
    body: JSON.stringify({ session_id: sessionId, message }),
  });
  const reader = response.body!.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read().catch(() => ({ done: true, value: undefined }));
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop()!;
    for (const line of lines) {
      const event = JSON.parse(line) as ChatEvent;
      if (event.type === "done") return event;
      if (event.type === "error") throw new ApiError(event.status, event.detail);
      onProgress(event);
    }
  }
  throw new ApiError(0, "Veza je prekinuta pre kraja odgovora. Pokušajte ponovo.", "interrupted");
}

export const api = {
  services: () => request<{ services: Service[] }>("/services", { cache: "no-store" }),
  barbers: (serviceId: number) =>
    request<{ barbers: Barber[] }>(`/services/${serviceId}/barbers`, { cache: "no-store" }),
  chat: chatStream,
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
