"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { formatPrice, serviceName } from "@/lib/format";
import { errorText, panelApi, PanelService, ServiceInput } from "@/lib/panel";

export default function Services() {
  const [services, setServices] = useState<PanelService[] | null>(null);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setServices((await panelApi.services()).services);
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Greška ostaje na ekranu, a forma otvorena, da se unos ne izgubi.
  async function save(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
      return;
    }
    setEditing(null);
    await load();
  }

  return (
    <section>
      {error && <div className="notice error">{error}</div>}
      {!services && !error && <p className="adm-muted">Učitavanje…</p>}

      {services?.map((s) =>
        editing === s.id ? (
          <ServiceForm
            key={s.id}
            initial={s}
            onSubmit={(data) => save(() => panelApi.updateService(s.id, data))}
            onCancel={() => setEditing(null)}
          />
        ) : (
          <div className={`adm-box adm-row ${s.active ? "" : "inactive"}`} key={s.id}>
            <div>
              <strong>{serviceName(s.name)}</strong>
              {!s.active && <span className="status cancelled">Neaktivna</span>}
              <div className="adm-muted">
                {s.duration_minutes} min · {formatPrice(s.price_eur)}
                {s.description ? ` · ${s.description}` : ""}
              </div>
            </div>
            <div className="actions">
              <button className="btn small" onClick={() => setEditing(s.id)}>
                Izmeni
              </button>
              <button
                className={`btn small ${s.active ? "danger" : ""}`}
                onClick={() => save(() => panelApi.updateService(s.id, { active: !s.active }))}
              >
                {s.active ? "Deaktiviraj" : "Aktiviraj"}
              </button>
            </div>
          </div>
        ),
      )}

      {editing === "new" ? (
        <ServiceForm onSubmit={(data) => save(() => panelApi.createService(data))} onCancel={() => setEditing(null)} />
      ) : (
        <button className="btn gold" onClick={() => setEditing("new")}>
          + Nova usluga
        </button>
      )}
      <p className="adm-muted">Izmena cene ili trajanja ne menja već zakazane termine.</p>
    </section>
  );
}

function ServiceForm({
  initial,
  onSubmit,
  onCancel,
}: {
  initial?: PanelService;
  onSubmit: (data: ServiceInput) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [duration, setDuration] = useState(String(initial?.duration_minutes ?? 30));
  const [price, setPrice] = useState(initial ? String(initial.price_eur) : "");

  function submit(event: FormEvent) {
    event.preventDefault();
    onSubmit({
      name,
      description: description.trim() || null,
      duration_minutes: Number(duration),
      price_eur: Number(price),
    });
  }

  return (
    <form className="adm-box adm-form" onSubmit={submit}>
      <label className="adm-field">
        Naziv
        <input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="adm-field">
        Opis
        <input maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} />
      </label>
      <label className="adm-field">
        Trajanje (min)
        <input type="number" required min={5} max={480} value={duration} onChange={(e) => setDuration(e.target.value)} />
      </label>
      <label className="adm-field">
        Cena (EUR)
        <input type="number" required min={0} step="0.01" value={price} onChange={(e) => setPrice(e.target.value)} />
      </label>
      <div className="actions">
        <button className="btn gold">Sačuvaj</button>
        <button type="button" className="btn" onClick={onCancel}>
          Odustani
        </button>
      </div>
    </form>
  );
}
