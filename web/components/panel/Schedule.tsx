"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { dayKey, formatDay, formatPrice, formatTime, serviceName } from "@/lib/format";
import { errorText, panelApi, PanelAppointment, PanelUser, Schedule as ScheduleData } from "@/lib/panel";

type View = "day" | "week";

// Datumi su YYYY-MM-DD; računanje u UTC podne izbegava pomeranje dana zbog zone i DST-a.
const noon = (day: string) => `${day}T12:00:00Z`;

function addDays(day: string, count: number): string {
  const date = new Date(noon(day));
  date.setUTCDate(date.getUTCDate() + count);
  return date.toISOString().slice(0, 10);
}

const weekdayOf = (day: string) => (new Date(noon(day)).getUTCDay() + 6) % 7; // 0 = ponedeljak

export default function Schedule({ user }: { user: PanelUser }) {
  const admin = user.role === "admin";
  const [view, setView] = useState<View>("day");
  const [day, setDay] = useState<string | null>(null); // null = današnji dan po satu salona
  const [barberId, setBarberId] = useState<number | null>(null);
  const [data, setData] = useState<ScheduleData | null>(null);
  const [barbers, setBarbers] = useState<ScheduleData["barbers"]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const id = ++latest.current;
    try {
      const result = await panelApi.schedule(day, view, barberId);
      if (id !== latest.current) return; // stigao je odgovor na stariji izbor
      setData(result);
      if (barberId === null) setBarbers(result.barbers);
      setError(null);
    } catch (e) {
      if (id === latest.current) setError(errorText(e));
    }
  }, [day, view, barberId]);

  useEffect(() => {
    load();
  }, [load]);

  async function act(appointment: PanelAppointment, action: "cancel" | "noShow") {
    setNotice(null);
    setError(null);
    try {
      if (action === "noShow") {
        await panelApi.noShow(appointment.id);
        setNotice("Termin je označen kao nedolazak.");
      } else {
        const result = await panelApi.cancel(appointment.id);
        setNotice(
          result.customer_notified
            ? "Termin je otkazan. Mušterija i frizer su obavešteni mejlom."
            : `Termin je otkazan. Mušterija nema email, pozovite je: ${appointment.customer_phone}.`,
        );
      }
    } catch (e) {
      await load();
      setError(errorText(e));
      return;
    }
    await load();
  }

  const step = view === "week" ? 7 : 1;
  const current = day ?? data?.today ?? null;
  const days: string[] = [];
  if (data) for (let d = data.date_from; d <= data.date_to; d = addDays(d, 1)) days.push(d);

  return (
    <section>
      <div className="adm-toolbar">
        <div className="actions">
          <button className={`btn ${view === "day" ? "gold" : ""}`} onClick={() => setView("day")}>
            Dan
          </button>
          <button className={`btn ${view === "week" ? "gold" : ""}`} onClick={() => setView("week")}>
            Nedelja
          </button>
        </div>
        <div className="actions">
          <button className="btn" aria-label="Prethodno" disabled={!current} onClick={() => setDay(addDays(current!, -step))}>
            ←
          </button>
          <input type="date" value={current ?? ""} onChange={(e) => setDay(e.target.value || null)} />
          <button className="btn" aria-label="Sledeće" disabled={!current} onClick={() => setDay(addDays(current!, step))}>
            →
          </button>
          <button className="btn" onClick={() => setDay(null)}>
            Danas
          </button>
        </div>
        {admin && (
          <select value={barberId ?? ""} onChange={(e) => setBarberId(Number(e.target.value) || null)}>
            <option value="">Svi frizeri</option>
            {barbers.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
        )}
        <button className="btn" onClick={load}>
          Osveži
        </button>
      </div>

      {notice && <div className="notice ok">{notice}</div>}
      {error && <div className="notice error">{error}</div>}
      {!data && !error && <p className="adm-muted">Učitavanje…</p>}

      {data && view === "day" && (
        <div className="adm-columns">
          {data.barbers.map((barber) => (
            <div className="adm-box" key={barber.id}>
              <h2>
                {barber.name}
                {!barber.active && <small> (neaktivan)</small>}
              </h2>
              <DayList data={data} day={data.date_from} barberId={barber.id} onAction={act} />
            </div>
          ))}
        </div>
      )}

      {data &&
        view === "week" &&
        days.map((d) => (
          <div className="adm-box adm-week-day" key={d}>
            <h2>{formatDay(noon(d))}</h2>
            <div className="adm-columns">
              {data.barbers.map((barber) => (
                <div key={barber.id}>
                  {data.barbers.length > 1 && <h3>{barber.name}</h3>}
                  <DayList data={data} day={d} barberId={barber.id} onAction={act} />
                </div>
              ))}
            </div>
          </div>
        ))}

      {data && data.barbers.length === 0 && <p className="adm-muted">Nema frizera.</p>}
    </section>
  );
}

type Action = (appointment: PanelAppointment, action: "cancel" | "noShow") => Promise<void>;

function DayList({ data, day, barberId, onAction }: { data: ScheduleData; day: string; barberId: number; onAction: Action }) {
  const weekday = weekdayOf(day);
  const hours = data.working_hours.filter((h) => h.barber_id === barberId && h.weekday === weekday);
  const timeOff = data.time_off.filter(
    (t) => t.barber_id === barberId && dayKey(t.start_at) <= day && day <= dayKey(t.end_at),
  );
  const appointments = data.appointments.filter((a) => a.barber_id === barberId && dayKey(a.start_at) === day);

  return (
    <>
      <p className="adm-muted">
        {hours.length ? hours.map((h) => `${h.start_time}–${h.end_time}`).join(", ") : "Neradan dan"}
      </p>
      {timeOff.map((t) => (
        <div className="notice" key={t.id}>
          Odsustvo {formatRange(t.start_at, t.end_at, day)}
          {t.reason ? ` · ${t.reason}` : ""}
        </div>
      ))}
      {appointments.length === 0 && <p className="adm-muted">Nema termina.</p>}
      {appointments.map((a) => (
        <AppointmentCard key={a.id} appointment={a} onAction={onAction} />
      ))}
    </>
  );
}

// Za odsustvo koje počinje ranije ili traje duže od prikazanog dana pišemo ceo dan.
function formatRange(start: string, end: string, day: string): string {
  const from = dayKey(start) < day ? "00:00" : formatTime(start);
  const to = dayKey(end) > day ? "24:00" : formatTime(end);
  return `${from}–${to}`;
}

function AppointmentCard({ appointment: a, onAction }: { appointment: PanelAppointment; onAction: Action }) {
  const [asking, setAsking] = useState<"cancel" | "noShow" | null>(null);
  const [working, setWorking] = useState(false);

  async function confirm() {
    setWorking(true);
    await onAction(a, asking!);
    setWorking(false);
    setAsking(null);
  }

  return (
    <article className={`adm-appt ${a.status}`}>
      <div className="adm-appt-time">
        {formatTime(a.start_at)}–{formatTime(a.ends_at)}
        {a.status === "no_show" && <span className="status cancelled">Nije došao</span>}
        {a.status === "completed" && <span className="status">Završeno</span>}
      </div>
      <div>
        <strong>{a.customer_name}</strong> · {serviceName(a.service)} · {formatPrice(a.price_eur)}
      </div>
      <div className="adm-muted">
        {a.customer_phone && <a href={`tel:${a.customer_phone}`}>{a.customer_phone}</a>}
        {a.customer_phone && a.customer_email && " · "}
        {a.customer_email}
        <br />
        {a.booking_reference}
      </div>
      {!asking && (a.can_cancel || a.can_mark_no_show) && (
        <div className="actions">
          {a.can_mark_no_show && (
            <button className="btn small" onClick={() => setAsking("noShow")}>
              Nije se pojavio
            </button>
          )}
          {a.can_cancel && (
            <button className="btn small danger" onClick={() => setAsking("cancel")}>
              Otkaži
            </button>
          )}
        </div>
      )}
      {asking && (
        <div className="actions">
          <span>{asking === "cancel" ? "Otkazati termin?" : "Označiti nedolazak?"}</span>
          <button className="btn small danger" disabled={working} onClick={confirm}>
            Da
          </button>
          <button className="btn small" disabled={working} onClick={() => setAsking(null)}>
            Ne
          </button>
        </div>
      )}
    </article>
  );
}
