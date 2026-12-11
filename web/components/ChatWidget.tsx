"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, Barber, Booking, Card, Service } from "@/lib/api";
import { dayKey, formatDay, formatPrice, formatShortDay, formatTime, formatWhen, serviceName } from "@/lib/format";
import { dict, errorText, Lang } from "@/lib/i18n";

type Message = { role: "user" | "bot" | "error"; text: string; cards?: Card[] };
// Vođeni izbor pre prve poruke agentu: prvo frizer, pa dan. `barber: null` je "bilo koji".
type Picker = { service: Service; barbers: Barber[]; barber?: Barber | null };

export const SERVICE_EVENT = "thecut:service";
const SESSION_KEY = "thecut.session";
const MESSAGES_KEY = "thecut.messages";
const MAX_SLOT_CHIPS = 6;

function sessionId(): string {
  let id = sessionStorage.getItem(SESSION_KEY);
  if (!id) {
    id = crypto.randomUUID();
    sessionStorage.setItem(SESSION_KEY, id);
  }
  return id;
}

export default function ChatWidget({ lang }: { lang: Lang }) {
  const t = dict(lang).chat;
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
          if (event.type === "status") setStatus(event.tool); // naziv alata, prevodi se pri prikazu
        }
      });
      setMessages((m) => [...m, { role: "bot", text: response.reply, cards: response.cards }]);
    } catch (error) {
      setMessages((m) => [...m, { role: "error", text: errorText(error, lang) }]);
    } finally {
      busy.current = false;
      setLoading(false);
      setDraft("");
      setStatus("");
    }
  }, [lang]);

  const startPicker = useCallback(async (service: Service) => {
    if (busy.current) return;
    try {
      const { barbers } = await api.barbers(service.id);
      setPicker({ service, barbers });
    } catch (error) {
      setMessages((m) => [...m, { role: "error", text: errorText(error, lang) }]);
    }
  }, [lang]);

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
        <div>{t.title}</div>
      </div>

      <div className="chat-log" ref={log} aria-live="polite">
        <div className="bubble bot">{t.greeting}</div>
        {messages.map((message, index) => (
          <div key={index} style={{ display: "contents" }}>
            <div className={`bubble ${message.role}`}>{message.text}</div>
            {message.cards?.map((card, cardIndex) => (
              <CardView
                key={cardIndex}
                card={card}
                lang={lang}
                active={index === messages.length - 1 && !loading}
                onSend={send}
              />
            ))}
          </div>
        ))}
        {picker && !loading && (
          <PickerCard picker={picker} lang={lang} onChange={setPicker} onSend={send} />
        )}
        {loading && draft && <div className="bubble bot">{draft}</div>}
        {loading && !draft && (
          <>
            <div className="bubble bot typing" aria-label={t.typing}>
              <i />
              <i />
              <i />
            </div>
            {t.tools[status] ? (
              <div className="typing-note">{t.tools[status]}</div>
            ) : (
              slow && <div className="typing-note">{t.slow}</div>
            )}
          </>
        )}
      </div>

      {messages.length === 0 && !picker && (
        <div className="quick-actions">
          {services.map((service) => (
            <button key={service.id} type="button" onClick={() => startPicker(service)} disabled={loading}>
              {serviceName(service.name, lang)}
            </button>
          ))}
        </div>
      )}

      <form className="chat-form" onSubmit={onSubmit}>
        <input
          aria-label={t.input}
          placeholder={t.placeholder}
          value={input}
          maxLength={1000}
          onChange={(e) => setInput(e.target.value)}
          disabled={loading}
        />
        <button className="send" aria-label={t.send} disabled={loading || !input.trim()}>
          ➤
        </button>
      </form>
      <div className="chat-note">
        {messages.length > 0 ? (
          <button type="button" className="chip" onClick={reset} disabled={loading}>
            {t.reset}
          </button>
        ) : (
          t.note
        )}
      </div>
    </div>
  );
}

function CardView({ card, lang, active, onSend }: { card: Card; lang: Lang; active: boolean; onSend: (text: string) => void }) {
  const { chat: t, say } = dict(lang);
  switch (card.type) {
    case "services":
      return (
        <div className="card">
          <h4>{t.services}</h4>
          <div className="slot-list">
            {card.services.map((s) => (
              <button
                key={s.id}
                className="chip"
                disabled={!active}
                onClick={() => onSend(say.service(serviceName(s.name, lang)))}
              >
                {serviceName(s.name, lang)} · {formatPrice(s.price_eur)}
              </button>
            ))}
          </div>
        </div>
      );
    case "barbers":
      return (
        <div className="card">
          <h4>{t.barbers}</h4>
          <BarberChips
            barbers={card.barbers}
            lang={lang}
            disabled={!active}
            onPick={(barber) => onSend(say.barber(barber?.name ?? say.anyBarber))}
          />
        </div>
      );
    case "slots":
      return (
        <div className="card">
          <h4>{t.slots}</h4>
          <div className="slot-list">
            {card.slots.slice(0, MAX_SLOT_CHIPS).map((slot) => (
              <button
                key={`${slot.barber_id}-${slot.start_at}`}
                className="chip"
                disabled={!active}
                onClick={() => onSend(say.slot(slot.barber, formatDay(slot.start_at, lang), formatTime(slot.start_at)))}
              >
                {formatShortDay(slot.start_at, lang)} · {formatTime(slot.start_at)}
                <br />
                {slot.barber}
              </button>
            ))}
          </div>
        </div>
      );
    case "confirm":
      return <ConfirmCard booking={card.booking} lang={lang} active={active} onSend={onSend} />;
    case "booked":
      return (
        <div className="card success">
          <h4>{t.booked}</h4>
          <BookingDetails booking={card.booking} lang={lang} withReference />
          {card.manage_url && (
            <a className="link" href={card.manage_url}>
              {t.manage}
            </a>
          )}
        </div>
      );
    case "cancelled":
      return (
        <div className="card">
          <h4>{t.cancelled}</h4>
          <BookingDetails booking={card.booking} lang={lang} withReference />
        </div>
      );
  }
}

type BarberChipsProps = { barbers: Barber[]; lang: Lang; disabled?: boolean; onPick: (barber: Barber | null) => void };

function BarberChips({ barbers, lang, disabled, onPick }: BarberChipsProps) {
  return (
    <div className="slot-list">
      {barbers.map((b) => (
        <button key={b.id} type="button" className="chip" disabled={disabled} onClick={() => onPick(b)}>
          {b.name}
        </button>
      ))}
      <button type="button" className="chip" disabled={disabled} onClick={() => onPick(null)}>
        {dict(lang).chat.anyBarber}
      </button>
    </div>
  );
}

type PickerProps = { picker: Picker; lang: Lang; onChange: (picker: Picker | null) => void; onSend: (text: string) => void };

// Usluga, frizer i dan se biraju bez modela; agent dobija sve u jednoj poruci.
function PickerCard({ picker, lang, onChange, onSend }: PickerProps) {
  const { chat: t, say } = dict(lang);
  const [date, setDate] = useState("");
  const service = serviceName(picker.service.name, lang);
  const chosen = picker.barber !== undefined;
  const ask = (when: string) => onSend(say.search(service, picker.barber?.name ?? say.anyBarber, when));

  const onDate = (event: FormEvent) => {
    event.preventDefault();
    const [year, month, day] = date.split("-");
    ask(`${day}.${month}.${year}`);
  };

  return (
    <div className="card">
      <h4>
        {service}: {chosen ? t.pickDay : t.pickBarber}
      </h4>
      {!chosen ? (
        <BarberChips barbers={picker.barbers} lang={lang} onPick={(barber) => onChange({ ...picker, barber })} />
      ) : (
        <>
          <div className="slot-list">
            <button type="button" className="chip" onClick={() => ask(say.today)}>
              {t.today}
            </button>
            <button type="button" className="chip" onClick={() => ask(say.tomorrow)}>
              {t.tomorrow}
            </button>
          </div>
          <form className="card-date" onSubmit={onDate}>
            <input
              aria-label={t.otherDate}
              type="date"
              required
              min={dayKey(new Date().toISOString())}
              value={date}
              onChange={(e) => setDate(e.target.value)}
            />
            <button className="chip">{t.showSlots}</button>
          </form>
        </>
      )}
      <button type="button" className="card-cancel" onClick={() => onChange(null)}>
        {t.giveUp}
      </button>
    </div>
  );
}

// Podaci idu uz "Da" u jednoj poruci, pa agent ne mora da ih traži posebno.
function ConfirmCard({ booking, lang, active, onSend }: { booking: Booking; lang: Lang; active: boolean; onSend: (text: string) => void }) {
  const { chat: t, say } = dict(lang);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");

  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    onSend(say.confirm(name.trim(), email.trim(), phone.trim()));
  };

  return (
    <form className="card" onSubmit={onSubmit}>
      <h4>{t.confirmTitle}</h4>
      <BookingDetails booking={booking} lang={lang} />
      <div className="card-fields">
        <input
          aria-label={t.fullName}
          placeholder={t.fullName}
          autoComplete="name"
          required
          pattern=".*\S.*"
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
          disabled={!active}
        />
        <input
          aria-label={t.email}
          placeholder={t.email}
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
          aria-label={t.phone}
          placeholder={t.orPhone}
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
          {t.confirm}
        </button>
        <button type="button" className="chip" disabled={!active} onClick={() => onSend(say.decline)}>
          {t.giveUp}
        </button>
      </div>
    </form>
  );
}

function BookingDetails({ booking, lang, withReference }: { booking: Booking; lang: Lang; withReference?: boolean }) {
  const t = dict(lang).fields;
  return (
    <dl>
      <dt>{t.service}</dt>
      <dd>{serviceName(booking.service, lang)}</dd>
      <dt>{t.barber}</dt>
      <dd>{booking.barber}</dd>
      <dt>{t.when}</dt>
      <dd>{formatWhen(booking.start_at, lang)}</dd>
      <dt>{t.price}</dt>
      <dd>{formatPrice(booking.price_eur)}</dd>
      {withReference && (
        <>
          <dt>{t.reference}</dt>
          <dd>{booking.booking_reference}</dd>
        </>
      )}
    </dl>
  );
}
