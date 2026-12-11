"use client";

import { useEffect, useState } from "react";
import { api, ApiError, ManagedBooking, WaitlistOffer as Offer } from "@/lib/api";
import { formatPrice, formatTime, formatWhen, serviceName } from "@/lib/format";
import { dict, errorText, Lang } from "@/lib/i18n";

export default function WaitlistOffer({ token, lang }: { token: string; lang: Lang }) {
  const { offer: t, fields, manage } = dict(lang);
  const [offer, setOffer] = useState<Offer | null>(null);
  const [booked, setBooked] = useState<ManagedBooking | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [gone, setGone] = useState(false);
  const [working, setWorking] = useState(false);

  useEffect(() => {
    api
      .offer(token)
      .then(setOffer)
      .catch((e: ApiError) => (e.status === 404 ? setGone(true) : setError(e)));
  }, [token]);

  async function accept() {
    setWorking(true);
    setError(null);
    try {
      setBooked(await api.acceptOffer(token));
    } catch (e) {
      // Rok je mogao da istekne dok je stranica bila otvorena.
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) setGone(true);
      else setError(e);
    } finally {
      setWorking(false);
    }
  }

  if (gone)
    return (
      <div className="panel">
        <h1>{t.gone}</h1>
        <p className="sub">{t.goneText}</p>
      </div>
    );

  const shown = booked ?? offer;
  if (!shown)
    return <div className="panel">{error ? <div className="notice error">{errorText(error, lang)}</div> : <p className="sub">{manage.loading}</p>}</div>;

  return (
    <div className="panel">
      <h1>{booked ? t.confirmed : t.free}</h1>
      <p className="sub">
        {booked ? t.mailed : t.heldUntil(formatTime(offer!.expires_at))}
      </p>
      {error ? <div className="notice error">{errorText(error, lang)}</div> : null}

      <dl className="detail">
        <dt>{fields.service}</dt>
        <dd>{serviceName(shown.service, lang)}</dd>
        <dt>{fields.barber}</dt>
        <dd>{shown.barber}</dd>
        <dt>{fields.when}</dt>
        <dd>{formatWhen(shown.start_at, lang)}</dd>
        <dt>{fields.price}</dt>
        <dd>{formatPrice(shown.price_eur)}</dd>
        <dt>{fields.name}</dt>
        <dd>{shown.customer_name}</dd>
      </dl>

      <div className="actions">
        {booked ? (
          booked.manage_url && (
            <a className="btn" href={booked.manage_url}>
              {t.manage}
            </a>
          )
        ) : (
          <button className="btn gold" onClick={accept} disabled={working}>
            {t.accept}
          </button>
        )}
      </div>
    </div>
  );
}
