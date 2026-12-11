"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, ManagedBooking, Slot } from "@/lib/api";
import { dayKey, formatDay, formatPrice, formatTime, formatWhen, serviceName } from "@/lib/format";
import { dict, errorText, Lang } from "@/lib/i18n";

type Mode = "view" | "confirm-cancel" | "pick-slot" | "confirm-move";

export default function ManageBooking({ token, lang }: { token: string; lang: Lang }) {
  const { manage: t, fields } = dict(lang);
  const router = useRouter();
  const [booking, setBooking] = useState<ManagedBooking | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [notFound, setNotFound] = useState(false);
  const [notice, setNotice] = useState<"cancelled" | "moved" | null>(null);
  const [mode, setMode] = useState<Mode>("view");
  const [slots, setSlots] = useState<Slot[] | null>(null);
  const [chosen, setChosen] = useState<Slot | null>(null);
  const [working, setWorking] = useState(false);

  useEffect(() => {
    api
      .booking(token)
      .then(setBooking)
      .catch((e: ApiError) => (e.status === 404 ? setNotFound(true) : setError(e)));
  }, [token]);

  async function run(action: () => Promise<void>) {
    setWorking(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e);
    } finally {
      setWorking(false);
    }
  }

  const cancel = () =>
    run(async () => {
      setBooking(await api.cancel(token));
      setNotice("cancelled");
      setMode("view");
    });

  const openPicker = () =>
    run(async () => {
      setSlots((await api.slots(token)).slots);
      setMode("pick-slot");
    });

  const move = () =>
    run(async () => {
      if (!chosen) return;
      const moved = await api.reschedule(token, chosen);
      setNotice("moved");
      setMode("view");
      setChosen(null);
      setBooking(moved);
      // Stari token više ne važi (pomeranje pravi novu rezervaciju), pa stranica prelazi na novi link.
      const newToken = moved.manage_url?.split("/").pop();
      if (newToken) router.replace(`/booking/${newToken}`);
    });

  if (notFound)
    return (
      <div className="panel">
        <h1>{t.notFound}</h1>
        <p className="sub">{t.notFoundText}</p>
      </div>
    );
  if (!booking)
    return <div className="panel">{error ? <div className="notice error">{errorText(error, lang)}</div> : <p className="sub">{t.loading}</p>}</div>;

  const cancelled = booking.status === "cancelled";
  return (
    <div className="panel">
      <h1>{t.title}</h1>
      <p className="sub">
        <span className={`status ${cancelled ? "cancelled" : ""}`}>{t.status[booking.status]}</span>
      </p>
      {notice && <div className="notice ok">{t[notice]}</div>}
      {error ? <div className="notice error">{errorText(error, lang)}</div> : null}

      <dl className="detail">
        <dt>{fields.service}</dt>
        <dd>{serviceName(booking.service, lang)}</dd>
        <dt>{fields.barber}</dt>
        <dd>{booking.barber}</dd>
        <dt>{fields.when}</dt>
        <dd>{formatWhen(booking.start_at, lang)}</dd>
        <dt>{fields.price}</dt>
        <dd>{formatPrice(booking.price_eur)}</dd>
        <dt>{fields.name}</dt>
        <dd>{booking.customer_name}</dd>
        <dt>{fields.reference}</dt>
        <dd>{booking.booking_reference}</dd>
      </dl>

      {booking.status === "confirmed" && !booking.can_change && (
        <div className="notice">
          {t.tooLate(formatCutoff(booking.cutoff_minutes))}
        </div>
      )}

      {booking.can_change && mode === "view" && (
        <div className="actions">
          <button className="btn gold" onClick={openPicker} disabled={working}>
            {t.move}
          </button>
          <button className="btn danger" onClick={() => setMode("confirm-cancel")} disabled={working}>
            {t.cancel}
          </button>
        </div>
      )}

      {mode === "confirm-cancel" && (
        <>
          <div className="notice">{t.askCancel}</div>
          <div className="actions">
            <button className="btn danger" onClick={cancel} disabled={working}>
              {t.yesCancel}
            </button>
            <button className="btn" onClick={() => setMode("view")} disabled={working}>
              {t.keep}
            </button>
          </div>
        </>
      )}

      {mode === "pick-slot" && (
        <>
          <h2 style={{ fontSize: "1.1rem", margin: "6px 0 0" }}>{t.pickNew}</h2>
          <SlotPicker
            slots={slots ?? []}
            lang={lang}
            onPick={(slot) => {
              setChosen(slot);
              setMode("confirm-move");
            }}
          />
          <div className="actions" style={{ marginTop: 18 }}>
            <button className="btn" onClick={() => setMode("view")}>
              {t.back}
            </button>
          </div>
        </>
      )}

      {mode === "confirm-move" && chosen && (
        <>
          <div className="notice">
            {t.askMove} <strong>{formatWhen(chosen.start_at, lang)}</strong> {t.withBarber} {chosen.barber}?
          </div>
          <div className="actions">
            <button className="btn gold" onClick={move} disabled={working}>
              {t.yesMove}
            </button>
            <button className="btn" onClick={() => setMode("pick-slot")} disabled={working}>
              {t.pickOther}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function SlotPicker({ slots, lang, onPick }: { slots: Slot[]; lang: Lang; onPick: (slot: Slot) => void }) {
  if (slots.length === 0)
    return <p className="sub" style={{ marginTop: 12 }}>{dict(lang).manage.noSlots}</p>;

  const byDay = new Map<string, Slot[]>();
  for (const slot of slots) {
    const key = dayKey(slot.start_at);
    byDay.set(key, [...(byDay.get(key) ?? []), slot]);
  }
  return (
    <>
      {[...byDay.entries()].map(([key, daySlots]) => (
        <div className="day-group" key={key}>
          <h3>{formatDay(daySlots[0].start_at, lang)}</h3>
          <div className="slot-grid">
            {daySlots.map((slot) => (
              <button className="btn" key={`${slot.barber_id}-${slot.start_at}`} onClick={() => onPick(slot)}>
                {formatTime(slot.start_at)}
                <small>{slot.barber}</small>
              </button>
            ))}
          </div>
        </div>
      ))}
    </>
  );
}

function formatCutoff(minutes: number): string {
  return minutes % 60 === 0 ? `${minutes / 60} h` : `${minutes} min`;
}
