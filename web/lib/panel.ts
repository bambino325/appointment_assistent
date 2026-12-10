// Klijent za panel API. Token živi u sessionStorage (nestaje zatvaranjem kartice).
import { ApiError, Booking, request } from "@/lib/api";

const TOKEN_KEY = "thecut_panel_token";

export type PanelUser = { id: number; first_name: string; role: "admin" | "barber" };

export type PanelAppointment = Booking & {
  id: number;
  barber_id: number;
  customer_name: string | null;
  customer_email: string | null;
  customer_phone: string | null;
  can_cancel: boolean;
  can_mark_no_show: boolean;
};

export type Interval = { weekday: number; start_time: string; end_time: string };
export type TimeOff = { id: number; barber_id: number; start_at: string; end_at: string; reason: string | null };

export type Schedule = {
  date_from: string;
  date_to: string;
  today: string;
  barbers: { id: number; name: string; active: boolean }[];
  working_hours: (Interval & { barber_id: number })[];
  time_off: TimeOff[];
  appointments: PanelAppointment[];
};

export type PanelService = {
  id: number;
  name: string;
  description: string | null;
  duration_minutes: number;
  price_eur: number;
  active: boolean;
};

export type ServiceInput = Omit<PanelService, "id" | "active">;

export type PanelEmployee = {
  id: number;
  first_name: string;
  last_name: string;
  email: string;
  role: "admin" | "barber";
  active: boolean;
  service_ids: number[];
  can_login: boolean;
};

export type EmployeeInput = Pick<PanelEmployee, "first_name" | "last_name" | "email" | "service_ids">;

export const session = {
  get: () => sessionStorage.getItem(TOKEN_KEY),
  set: (token: string) => sessionStorage.setItem(TOKEN_KEY, token),
  clear: () => sessionStorage.removeItem(TOKEN_KEY),
};

// Panel se prijavljuje na ovo da bi se vratio na formu kad sesija istekne.
let onExpired: () => void = () => {};
export const onSessionExpired = (handler: () => void) => {
  onExpired = handler;
};

async function call<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  try {
    return await request<T>(`/panel${path}`, {
      method,
      cache: "no-store",
      headers: { Authorization: `Bearer ${session.get() ?? ""}` },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      session.clear();
      onExpired();
    }
    throw e;
  }
}

export const panelApi = {
  login: (email: string, password: string) =>
    request<{ token: string; user: PanelUser }>("/panel/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  me: () => call<PanelUser>("/me"),
  schedule: (day: string | null, view: "day" | "week", barberId: number | null) => {
    const query = new URLSearchParams({ view });
    if (day) query.set("day", day);
    if (barberId) query.set("barber_id", String(barberId));
    return call<Schedule>(`/schedule?${query}`);
  },
  noShow: (id: number) => call<PanelAppointment>(`/appointments/${id}/no-show`, "POST"),
  cancel: (id: number) =>
    call<{ appointment: PanelAppointment; customer_notified: boolean }>(`/appointments/${id}/cancel`, "POST"),
  services: () => call<{ services: PanelService[] }>("/services"),
  createService: (data: ServiceInput) => call<PanelService>("/services", "POST", data),
  updateService: (id: number, data: Partial<ServiceInput & { active: boolean }>) =>
    call<PanelService>(`/services/${id}`, "PATCH", data),
  employees: () => call<{ employees: PanelEmployee[] }>("/employees"),
  createEmployee: (data: EmployeeInput) => call<PanelEmployee>("/employees", "POST", data),
  updateEmployee: (id: number, data: Partial<EmployeeInput & { active: boolean }>) =>
    call<PanelEmployee & { conflicts: PanelAppointment[] }>(`/employees/${id}`, "PATCH", data),
  availability: (id: number) =>
    call<{ working_hours: Interval[]; time_off: TimeOff[] }>(`/employees/${id}/availability`),
  saveWorkingHours: (id: number, intervals: Interval[]) =>
    call<{ working_hours: Interval[]; conflicts: PanelAppointment[] }>(`/employees/${id}/working-hours`, "PUT", {
      intervals: intervals.map(({ weekday, start_time, end_time }) => ({ weekday, start_time, end_time })),
    }),
  addTimeOff: (id: number, data: { start_at: string; end_at: string; reason: string | null }) =>
    call<{ time_off: TimeOff; conflicts: PanelAppointment[] }>(`/employees/${id}/time-off`, "POST", data),
  deleteTimeOff: (id: number) => call<void>(`/time-off/${id}`, "DELETE"),
};

export const errorText = (e: unknown) => (e instanceof ApiError ? e.message : "Došlo je do greške. Pokušajte ponovo.");
