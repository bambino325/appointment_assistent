"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, Barber, Booking, Card, Service } from "@/lib/api";
import { dayKey, formatDay, formatPrice, formatShortDay, formatTime, formatWhen, serviceName } from "@/lib/format";

type Message = { role: "user" | "bot" | "error"; text: string; cards?: Card[] };
// Vođeni izbor pre prve poruke agentu: bez `barber` se bira frizer, sa njim dan.
type Picker = { service: Service; barbers: Barber[]; barber?: string };

export const SERVICE_EVENT = "thecut:service";
const SESSION_KEY = "thecut.session";
const MESSAGES_KEY = "thecut.messages";
const GREETING = "Zdravo! Kako mogu da pomognem? Mogu da zakažem, pomerim ili otkažem termin.";
const MAX_SLOT_CHIPS = 6;

// Šta mušterija vidi dok agent koristi alat.
const TOOL_STATUS: Record<string, string> = {
  list_services: "Gledam ponudu usluga…",
  list_employees: "Gledam ko radi tu uslugu…",
  resolve_datetime: "Računam datum…",
  find_available_slots: "Tražim slobodne termine…",
  hold_slot: "Čuvam termin…",
  confirm_booking: "Potvrđujem rezervaciju…",
  request_verification: "Šaljem kod…",
  verify_code: "Proveravam kod…",
  get_booking: "Tražim rezervaciju…",
  cancel_booking: "Otkazujem termin…",
  reschedule_booking: "Pomeram termin…",
  join_waitlist: "Upisujem na listu čekanja…",
};

function sessionId(): string {
  let id = sessionStorage.getItem(SESSION_KEY);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(SESSION_KEY, id);
  }
  return id;
}

export default function ChatWidget() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [slow, setSlow] = useState(false);
  const [draft, setDraft] = useState(""); // odgovor dok pristiže
  const [status, setStatus] = useState("");
  const [services, setServices] = useState<Service[]>([]);
  const [picker, setPicker] = useState<Picker | null>(null);
  const busy = useRef(false);
  const log = useRef<HTMLDivElement>(null);
  const restored = useRef(false);

  // Razgovor traje dok je tab otvoren (sessionStorage), pa osvežavanje ne gubi tok.
  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(MESSAGES_KEY);
      if (saved) setMessages(JSON.parse(saved));
    } catch {
      sessionStorage.removeItem(MESSAGES_KEY);
    }
    restored.current = true;
  }, []);

  useEffect(() => {
    if (restored.current) sessionStorage.setItem(MESSAGES_KEY, JSON.stringify(messages));
    log.current?.scrollTo({ top: log.current.scrollHeight, behavior: "smooth" });
  }, [messages, loading, picker]);

  // Dok tekst pristiže skroluje se bez animacije, inače se animacije sustižu.
  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [draft, status]);

  // Bez liste usluga nema dugmadi, ali kucanje radi.
  useEffect(() => {
    api.services().then((r) => setServices(r.services)).catch(() => {});
  }, []);

  useEffect(() => {
    if (!loading) return setSlow(false);
    const timer = setTimeout(() => setSlow(true), 12000);
    return () => clearTimeout(timer);
  }, [loading]);

  const send = useCallback(async (raw: string) => {
    const text = raw.trim();
    if (!text || busy.current) return;
    busy.current = true;
    setLoading(true);
    setPicker(null);
    setMessages((m) => [...m, { role: "user", text }]);
    try {
      const response = await api.chat(sessionId(), text, (event) => {
        if (event.type === "delta") {
          setStatus("");
          setDraft((d) => d + event.text);
        } else {
          setDraft("");
          if (event.type === "status") setStatus(TOOL_STATUS[event.tool] ?? "");
        }
      });
      setMessages((m) => [...m, { role: "bot", text: response.reply, cards: response.cards }]);
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Došlo je do greške. Pokušajte ponovo.";
      setMessages((m) => [...m, { role: "error", text: message }]);
    } finally {
      busy.current = false;
      setLoading(false);
      setDraft("");
      setStatus("");
    }
  }, []);

  const startPicker = useCallback(async (service: Service) => {
    if (busy.current) return;
    try {
      const { barbers } = await api.barbers(service.id);
      setPicker({ service, barbers });
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Došlo je do greške. Pokušajte ponovo.";
      setMessages((m) => [...m, { role: "error", text: message }]);
    }
  }, []);

  // Dugmad "Rezerviši" sa ostatka sajta otvaraju izbor frizera za tu uslugu.
  useEffect(() => {
    const onService = (event: Event) => void startPicker((event as CustomEvent<Service>).detail);
    window.addEventListener(SERVICE_EVENT, onService);
    return () => window.removeEventListener(SERVICE_EVENT, onService);
  }, [startPicker]);

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const text = input;
    setInput("");
    void send(text);
  };

  const reset = () => {
    sessionStorage.removeItem(SESSION_KEY);
    sessionStorage.removeItem(MESSAGES_KEY);
    setMessages([]);
    setPicker(null);
  };

  return (
    <div className="chat-card" id="booking-chat">
      <div className="chat-head">
        <div className="bot-icon">✦</div>
        <div>The Cut asistent</div>
      </div>

      <div className="chat-log" ref={log} aria-live="polite">
        <div className="bubble bot">{GREETING}</div>
        {messages.map((message, index) => (
          <div key={index} style={{ display: "contents" }}>
            <div className={`bubble ${message.role}`}>{message.text}</div>
            {message.cards?.map((card, cardIndex) => (
              <CardView
                key={cardIndex}
                card={card}
                active={index === messages.length - 1 && !loading}
                onSend={send}
              />
            ))}
          </div>
        ))}
        {picker && !loading && (
          <PickerCard picker={picker} onChange={setPicker} onSend={send} />
        )}
        {loading && draft && <div className="bubble bot">{draft}</div>}
        {loading && !draft && (
          <>
            <div className="bubble bot typing" aria-label="Asistent kuca">
              <i />
              <i />
              <i />
            </div>
            {status ? (
              <div className="typing-note">{status}</div>
            ) : (
              slow && <div className="typing-note">Asistent radi na lokalnom modelu, odgovor može potrajati…</div>
            )}
          </>
        )}
      </div>

      {messages.length === 0 && !picker && (
        <div className="quick-actions">
          {services.map((service) => (
            <button key={service.id} type="button" onClick={() => startPicker(service)} disabled={loading}>
              {serviceName(service.name)}
            </button>
          ))}
        </div>
      )}

      <form className="chat-form" onSubmit={onSubmit}>
        <input
          aria-label="Vaša poruka"
          placeholder="Napišite poruku…"
          value={input}
          maxLength={1000}
          onChange={(e) => setInput(e.target.value)}
          disabled={loading}
        />
        <button className="send" aria-label="Pošalji poruku" disabled={loading || !input.trim()}>
          ➤
        </button>
      </form>
      <div className="chat-note">
        {messages.length > 0 ? (
          <button type="button" className="chip" onClick={reset} disabled={loading}>
            Novi razgovor
          </button>
        ) : (
          "Termin je potvrđen tek kada ga vi potvrdite u razgovoru."
        )}
      </div>
    </div>
  );
}

function CardView({ card, active, onSend }: { card: Card; active: boolean; onSend: (text: string) => void }) {
  switch (card.type) {
    case "services":
      return (
        <div className="card">
          <h4>Usluge</h4>
          <div className="slot-list">
            {card.services.map((s) => (
              <button
                key={s.id}
                className="chip"
                disabled={!active}
                onClick={() => onSend(`Biram uslugu: ${serviceName(s.name)}`)}
              >
                {serviceName(s.name)} · {formatPrice(s.price_eur)}
              </button>
            ))}
          </div>
        </div>
      );
    case "barbers":
      return (
        <div className="card">
          <h4>Frizeri</h4>
          <BarberChips barbers={card.barbers} disabled={!active} onPick={(name) => onSend(`Biram frizera: ${name}`)} />
        </div>
      );
    case "slots":
      return (
        <div className="card">
          <h4>Slobodni termini</h4>
          <div className="slot-list">
            {card.slots.slice(0, MAX_SLOT_CHIPS).map((slot) => (
              <button
                key={`${slot.barber_id}-${slot.start_at}`}
                className="chip"
                disabled={!active}
                onClick={() =>
                  onSend(`Biram termin: ${slot.barber}, ${formatDay(slot.start_at)} u ${formatTime(slot.start_at)}`)
                }
              >
                {formatShortDay(slot.start_at)} · {formatTime(slot.start_at)}
                <br />
                {slot.barber}
              </button>
            ))}
          </div>
        </div>
      );
    case "confirm":
      return <ConfirmCard booking={card.booking} active={active} onSend={onSend} />;
    case "booked":
      return (
        <div className="card success">
          <h4>Termin je zakazan</h4>
          <BookingDetails booking={card.booking} withReference />
          {card.manage_url && (
            <a className="link" href={card.manage_url}>
              Otkaži ili pomeri termin
            </a>
          )}
        </div>
      );
    case "cancelled":
      return (
        <div className="card">
          <h4>Termin je otkazan</h4>
          <BookingDetails booking={card.booking} withReference />
        </div>
      );
  }
}

const ANY_BARBER = "bilo koji";

function BarberChips({ barbers, disabled, onPick }: { barbers: Barber[]; disabled?: boolean; onPick: (name: string) => void }) {
  return (
    <div className="slot-list">
      {barbers.map((b) => (
        <button key={b.id} type="button" className="chip" disabled={disabled} onClick={() => onPick(b.name)}>
          {b.name}
        </button>
      ))}
      <button type="button" className="chip" disabled={disabled} onClick={() => onPick(ANY_BARBER)}>
        Bilo koji
      </button>
    </div>
  );
}

// Usluga, frizer i dan se biraju bez modela; agent dobija sve u jednoj poruci.
function PickerCard({ picker, onChange, onSend }: { picker: Picker; onChange: (picker: Picker | null) => void; onSend: (text: string) => void }) {
  const [date, setDate] = useState("");
  const service = serviceName(picker.service.name);
  const ask = (when: string) =>
    onSend(`Biram uslugu: ${service}, frizer: ${picker.barber}, kada: ${when}. Koji termini su slobodni?`);

  const onDate = (event: FormEvent) => {
    event.preventDefault();
    const [year, month, day] = date.split("-");
    ask(`${day}.${month}.${year}`);
  };

  return (
    <div className="card">
      <h4>
        {service}: {picker.barber ? "izaberite dan" : "izaberite frizera"}
      </h4>
      {!picker.barber ? (
        <BarberChips barbers={picker.barbers} onPick={(barber) => onChange({ ...picker, barber })} />
      ) : (
        <>
          <div className="slot-list">
            <button type="button" className="chip" onClick={() => ask("danas")}>
              Danas
            </button>
            <button type="button" className="chip" onClick={() => ask("sutra")}>
              Sutra
            </button>
          </div>
          <form className="card-date" onSubmit={onDate}>
            <input
              aria-label="Drugi datum"
              type="date"
              required
              min={dayKey(new Date().toISOString())}
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
            <button className="chip">Prikaži termine</button>
          </form>
        </>
      )}
      <button type="button" className="card-cancel" onClick={() => onChange(null)}>
        Odustani
      </button>
    </div>
  );
}

// Podaci idu uz "Da" u jednoj poruci, pa agent ne mora da ih traži posebno.
function ConfirmCard({ booking, active, onSend }: { booking: Booking; active: boolean; onSend: (text: string) => void }) {
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    const details = [`Ime: ${name.trim()}`];
    if (email.trim()) details.push(`email: ${email.trim()}`);
    if (phone.trim()) details.push(`telefon: ${phone.trim()}`);
    onSend(`Da, potvrđujem. ${details.join(", ")}`);
  };

  return (
    <form className="card" onSubmit={onSubmit}>
      <h4>Potvrdite termin</h4>
      <BookingDetails booking={booking} />
      <div className="card-fields">
        <input
          aria-label="Ime i prezime"
          placeholder="Ime i prezime"
          autoComplete="name"
          required
          pattern=".*\S.*"
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={!active}
        />
        <input
          aria-label="Email"
          placeholder="Email"
          type="email"
          autoComplete="email"
          required={!phone.trim()}
          pattern=".+@.+\..+"
          maxLength={200}
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          disabled={!active}
        />
        <input
          aria-label="Telefon"
          placeholder="ili telefon"
          type="tel"
          autoComplete="tel"
          maxLength={30}
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          disabled={!active}
        />
      </div>
      <div className="card-actions">
        <button className="primary" disabled={!active}>
          Potvrdi termin
        </button>
        <button type="button" className="chip" disabled={!active} onClick={() => onSend("Ne, odustajem")}>
          Odustani
        </button>
      </div>
    </form>
  );
}

function BookingDetails({ booking, withReference }: { booking: Booking; withReference?: boolean }) {
  return (
    <dl>
      <dt>Usluga</dt>
      <dd>{serviceName(booking.service)}</dd>
      <dt>Frizer</dt>
      <dd>{booking.barber}</dd>
      <dt>Termin</dt>
      <dd>{formatWhen(booking.start_at)}</dd>
      <dt>Cena</dt>
      <dd>{formatPrice(booking.price_eur)}</dd>
      {withReference && (
        <>
          <dt>Referenca</dt>
          <dd>{booking.booking_reference}</dd>
        </>
      )}
    </dl>
  );
}
