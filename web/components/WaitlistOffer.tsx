"use client";

import { useEffect, useState } from "react";
import { api, ApiError, ManagedBooking, WaitlistOffer as Offer } from "@/lib/api";
import { formatPrice, formatTime, formatWhen, serviceName } from "@/lib/format";

export default function WaitlistOffer({ token }: { token: string }) {
  const [offer, setOffer] = useState<Offer | null>(null);
  const [booked, setBooked] = useState<ManagedBooking | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [gone, setGone] = useState(false);
  const [working, setWorking] = useState(false);

  useEffect(() => {
    api
      .offer(token)
      .then(setOffer)
      .catch((e: ApiError) => (e.status === 404 ? setGone(true) : setError(e.message)));
  }, [token]);

  async function accept() {
    setWorking(true);
    setError(null);
    try {
      setBooked(await api.acceptOffer(token));
    } catch (e) {
      // Rok je mogao da istekne dok je stranica bila otvorena.
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) setGone(true);
      else setError(e instanceof ApiError ? e.message : "Došlo je do greške. Pokušajte ponovo.");
    } finally {
      setWorking(false);
    }
  }

  if (gone)
    return (
      <div className="panel">
        <h1>Ponuda više ne važi</h1>
        <p className="sub">Istekao je rok ili je termin već prihvaćen. Ako ste ga prihvatili, potvrda je u vašem mejlu.</p>
      </div>
    );

  const shown = booked ?? offer;
  if (!shown)
    return <div className="panel">{error ? <div className="notice error">{error}</div> : <p className="sub">Učitavanje…</p>}</div>;

  return (
    <div className="panel">
      <h1>{booked ? "Termin je potvrđen" : "Oslobodio se termin"}</h1>
      <p className="sub">
        {booked ? "Potvrdu smo poslali na vaš email." : `Čuvamo ga za vas do ${formatTime(offer!.expires_at)}.`}
      </p>
      {error && <div className="notice error">{error}</div>}

      <dl className="detail">
        <dt>Usluga</dt>
        <dd>{serviceName(shown.service)}</dd>
        <dt>Frizer</dt>
        <dd>{shown.barber}</dd>
        <dt>Termin</dt>
        <dd>{formatWhen(shown.start_at)}</dd>
        <dt>Cena</dt>
        <dd>{formatPrice(shown.price_eur)}</dd>
        <dt>Ime</dt>
        <dd>{shown.customer_name}</dd>
      </dl>

      <div className="actions">
        {booked ? (
          booked.manage_url && (
            <a className="btn" href={booked.manage_url}>
              Upravljaj rezervacijom
            </a>
          )
        ) : (
          <button className="btn gold" onClick={accept} disabled={working}>
            Prihvatam termin
          </button>
        )}
      </div>
    </div>
  );
}
