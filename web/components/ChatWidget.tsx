"use client";

import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, Booking, Card } from "@/lib/api";
import { formatDay, formatPrice, formatShortDay, formatTime, formatWhen, serviceName } from "@/lib/format";

type Message = { role: "user" | "bot" | "error"; text: string; cards?: Card[] };

export const PROMPT_EVENT = "thecut:prompt";
const SESSION_KEY = "thecut.session";
const MESSAGES_KEY = "thecut.messages";
const GREETING = "Zdravo! Kako mogu da pomognem? Mogu da zakažem, pomerim ili otkažem termin.";
const QUICK = [
  { label: "Zakaži šišanje", text: "Želim da zakažem šišanje" },
  { label: "Brada", text: "Želim da zakažem brijanje brade" },
  { label: "Šišanje + brada", text: "Želim da zakažem šišanje i bradu" },
];
const MAX_SLOT_CHIPS = 6;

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
  }, [messages, loading]);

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
    setMessages((m) => [...m, { role: "user", text }]);
    try {
      const response = await api.chat(sessionId(), text);
      setMessages((m) => [...m, { role: "bot", text: response.reply, cards: response.cards }]);
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Došlo je do greške. Pokušajte ponovo.";
      setMessages((m) => [...m, { role: "error", text: message }]);
    } finally {
      busy.current = false;
      setLoading(false);
    }
  }, []);

  // Dugmad "Rezerviši" sa ostatka sajta šalju poruku u chat.
  useEffect(() => {
    const onPrompt = (event: Event) => send((event as CustomEvent<string>).detail);
    window.addEventListener(PROMPT_EVENT, onPrompt);
    return () => window.removeEventListener(PROMPT_EVENT, onPrompt);
  }, [send]);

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
        {loading && (
          <>
            <div className="bubble bot typing" aria-label="Asistent kuca">
              <i />
              <i />
              <i />
            </div>
            {slow && <div className="typing-note">Asistent radi na lokalnom modelu, odgovor može potrajati…</div>}
          </>
        )}
      </div>

      {messages.length === 0 && (
        <div className="quick-actions">
          {QUICK.map((q) => (
            <button key={q.label} type="button" onClick={() => send(q.text)} disabled={loading}>
              {q.label}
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
      return (
        <div className="card">
          <h4>Potvrdite termin</h4>
          <BookingDetails booking={card.booking} />
          <div className="card-actions">
            <button className="primary" disabled={!active} onClick={() => onSend("Da, potvrđujem")}>
              Potvrdi termin
            </button>
            <button className="chip" disabled={!active} onClick={() => onSend("Ne, odustajem")}>
              Odustani
            </button>
          </div>
        </div>
      );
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
