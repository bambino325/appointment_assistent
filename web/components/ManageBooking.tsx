"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { api, ApiError, ManagedBooking, Slot } from "@/lib/api";
import { dayKey, formatDay, formatPrice, formatTime, formatWhen, serviceName } from "@/lib/format";

type Mode = "view" | "confirm-cancel" | "pick-slot" | "confirm-move";

export default function ManageBooking({ token }: { token: string }) {
  const router = useRouter();
  const [booking, setBooking] = useState<ManagedBooking | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("view");
  const [slots, setSlots] = useState<Slot[] | null>(null);
  const [chosen, setChosen] = useState<Slot | null>(null);
  const [working, setWorking] = useState(false);

  useEffect(() => {
    api
      .booking(token)
      .then(setBooking)
      .catch((e: ApiError) => (e.status === 404 ? setNotFound(true) : setError(e.message)));
  }, [token]);

  async function run(action: () => Promise<void>) {
    setWorking(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Došlo je do greške. Pokušajte ponovo.");
    } finally {
      setWorking(false);
    }
  }

  const cancel = () =>
    run(async () => {
      setBooking(await api.cancel(token));
      setNotice("Termin je otkazan.");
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
      setNotice("Termin je pomeren. Novi link za upravljanje je poslat na vaš email.");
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
        <h1>Rezervacija nije pronađena</h1>
        <p className="sub">Link nije ispravan ili više ne važi. Proverite poslednji mejl koji ste dobili od nas.</p>
      </div>
    );
  if (!booking)
    return <div className="panel">{error ? <div className="notice error">{error}</div> : <p className="sub">Učitavanje…</p>}</div>;

  const cancelled = booking.status === "cancelled";
  return (
    <div className="panel">
      <h1>Vaša rezervacija</h1>
      <p className="sub">
        <span className={`status ${cancelled ? "cancelled" : ""}`}>{cancelled ? "Otkazano" : statusLabel(booking.status)}</span>
      </p>
      {notice && <div className="notice ok">{notice}</div>}
      {error && <div className="notice error">{error}</div>}

      <dl className="detail">
        <dt>Usluga</dt>
        <dd>{serviceName(booking.service)}</dd>
        <dt>Frizer</dt>
        <dd>{booking.barber}</dd>
        <dt>Termin</dt>
        <dd>{formatWhen(booking.start_at)}</dd>
        <dt>Cena</dt>
        <dd>{formatPrice(booking.price_eur)}</dd>
        <dt>Ime</dt>
        <dd>{booking.customer_name}</dd>
        <dt>Referenca</dt>
        <dd>{booking.booking_reference}</dd>
      </dl>

      {booking.status === "confirmed" && !booking.can_change && (
        <div className="notice">
          Termin se može otkazati ili pomeriti najkasnije {formatCutoff(booking.cutoff_minutes)} pre početka. Za izmenu nas
          kontaktirajte direktno.
        </div>
      )}

      {booking.can_change && mode === "view" && (
        <div className="actions">
          <button className="btn gold" onClick={openPicker} disabled={working}>
            Pomeri termin
          </button>
          <button className="btn danger" onClick={() => setMode("confirm-cancel")} disabled={working}>
            Otkaži termin
          </button>
        </div>
      )}

      {mode === "confirm-cancel" && (
        <>
          <div className="notice">Da li ste sigurni da želite da otkažete ovaj termin?</div>
          <div className="actions">
            <button className="btn danger" onClick={cancel} disabled={working}>
              Da, otkaži termin
            </button>
            <button className="btn" onClick={() => setMode("view")} disabled={working}>
              Ne, zadrži
            </button>
          </div>
        </>
      )}

      {mode === "pick-slot" && (
        <>
          <h2 style={{ fontSize: "1.1rem", margin: "6px 0 0" }}>Izaberite novi termin</h2>
          <SlotPicker
            slots={slots ?? []}
            onPick={(slot) => {
              setChosen(slot);
              setMode("confirm-move");
            }}
          />
          <div className="actions" style={{ marginTop: 18 }}>
            <button className="btn" onClick={() => setMode("view")}>
              Nazad
            </button>
          </div>
        </>
      )}

      {mode === "confirm-move" && chosen && (
        <>
          <div className="notice">
            Pomeriti termin na <strong>{formatWhen(chosen.start_at)}</strong> kod frizera {chosen.barber}?
          </div>
          <div className="actions">
            <button className="btn gold" onClick={move} disabled={working}>
              Da, pomeri termin
            </button>
            <button className="btn" onClick={() => setMode("pick-slot")} disabled={working}>
              Izaberi drugi
            </button>
          </div>
        </>
      )}
    </div>
  );
}

function SlotPicker({ slots, onPick }: { slots: Slot[]; onPick: (slot: Slot) => void }) {
  if (slots.length === 0)
    return <p className="sub" style={{ marginTop: 12 }}>Trenutno nema slobodnih termina u narednih 14 dana.</p>;

  const byDay = new Map<string, Slot[]>();
  for (const slot of slots) {
    const key = dayKey(slot.start_at);
    byDay.set(key, [...(byDay.get(key) ?? []), slot]);
  }
  return (
    <>
      {[...byDay.entries()].map(([key, daySlots]) => (
        <div className="day-group" key={key}>
          <h3>{formatDay(daySlots[0].start_at)}</h3>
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

function statusLabel(status: ManagedBooking["status"]): string {
  return { held: "Na čekanju", confirmed: "Potvrđeno", cancelled: "Otkazano", completed: "Završeno", no_show: "Nije se pojavio" }[status];
}

function formatCutoff(minutes: number): string {
  return minutes % 60 === 0 ? `${minutes / 60} h` : `${minutes} min`;
}
