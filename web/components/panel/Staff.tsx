"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { formatShortDay, formatTime, formatWhen, serviceName } from "@/lib/format";
import {
  EmployeeInput,
  errorText,
  Interval,
  panelApi,
  PanelAppointment,
  PanelEmployee,
  PanelService,
  TimeOff,
} from "@/lib/panel";

const WEEKDAYS = ["Ponedeljak", "Utorak", "Sreda", "Četvrtak", "Petak", "Subota", "Nedelja"];

export default function Staff() {
  const [employees, setEmployees] = useState<PanelEmployee[] | null>(null);
  const [services, setServices] = useState<PanelService[]>([]);
  const [selected, setSelected] = useState<number | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [staff, catalog] = await Promise.all([panelApi.employees(), panelApi.services()]);
      setEmployees(staff.employees);
      setServices(catalog.services);
    } catch (e) {
      setError(errorText(e));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const employee = employees?.find((e) => e.id === selected);

  return (
    <section>
      {error && <div className="notice error">{error}</div>}
      {!employees && !error && <p className="adm-muted">Učitavanje…</p>}

      <div className="actions adm-people">
        {employees?.map((e) => (
          <button key={e.id} className={`btn ${selected === e.id ? "gold" : ""}`} onClick={() => setSelected(e.id)}>
            {e.first_name} {e.last_name}
            {!e.active && " (neaktivan)"}
          </button>
        ))}
        {employees && (
          <button className={`btn ${selected === "new" ? "gold" : ""}`} onClick={() => setSelected("new")}>
            + Novi frizer
          </button>
        )}
      </div>

      {selected === "new" && (
        <Profile
          services={services}
          onSaved={async (id) => {
            await load();
            setSelected(id);
          }}
        />
      )}

      {employee && (
        // key: pri promeni osobe forme kreću iz njenih podataka
        <div key={employee.id}>
          <Profile employee={employee} services={services} onSaved={load} />
          {employee.role === "barber" && <Availability employeeId={employee.id} />}
        </div>
      )}
    </section>
  );
}

function Profile({
  employee,
  services,
  onSaved,
}: {
  employee?: PanelEmployee;
  services: PanelService[];
  onSaved: (id: number) => void;
}) {
  const barber = employee?.role !== "admin";
  const [firstName, setFirstName] = useState(employee?.first_name ?? "");
  const [lastName, setLastName] = useState(employee?.last_name ?? "");
  const [email, setEmail] = useState(employee?.email ?? "");
  const [serviceIds, setServiceIds] = useState<number[]>(employee?.service_ids ?? []);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [conflicts, setConflicts] = useState<PanelAppointment[]>([]);

  async function run(action: () => Promise<void>) {
    setError(null);
    setNotice(null);
    setConflicts([]);
    try {
      await action();
    } catch (e) {
      setError(errorText(e));
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    const data: EmployeeInput = {
      first_name: firstName,
      last_name: lastName,
      email,
      service_ids: barber ? serviceIds : [],
    };
    run(async () => {
      const saved = employee ? await panelApi.updateEmployee(employee.id, data) : await panelApi.createEmployee(data);
      setNotice("Sačuvano.");
      onSaved(saved.id);
    });
  }

  const toggleActive = () =>
    run(async () => {
      const saved = await panelApi.updateEmployee(employee!.id, { active: !employee!.active });
      setConflicts(saved.conflicts);
      setNotice(saved.active ? "Nalog je aktiviran." : "Nalog je deaktiviran.");
      onSaved(saved.id);
    });

  return (
    <form className="adm-box adm-form" onSubmit={submit}>
      <h2>{employee ? "Podaci" : "Novi frizer"}</h2>
      {error && <div className="notice error">{error}</div>}
      {notice && <div className="notice ok">{notice}</div>}
      <Conflicts items={conflicts} />
      <label className="adm-field">
        Ime
        <input required maxLength={100} value={firstName} onChange={(e) => setFirstName(e.target.value)} />
      </label>
      <label className="adm-field">
        Prezime
        <input required maxLength={100} value={lastName} onChange={(e) => setLastName(e.target.value)} />
      </label>
      <label className="adm-field">
        Email
        <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      {barber && (
        <fieldset className="adm-checks">
          <legend>Usluge koje radi</legend>
          {services.map((s) => (
            <label key={s.id}>
              <input
                type="checkbox"
                checked={serviceIds.includes(s.id)}
                onChange={(e) =>
                  setServiceIds(e.target.checked ? [...serviceIds, s.id] : serviceIds.filter((id) => id !== s.id))
                }
              />
              {serviceName(s.name)}
              {!s.active && " (neaktivna)"}
            </label>
          ))}
        </fieldset>
      )}
      <div className="actions">
        <button className="btn gold">Sačuvaj</button>
        {employee && (
          <button type="button" className={`btn ${employee.active ? "danger" : ""}`} onClick={toggleActive}>
            {employee.active ? "Deaktiviraj nalog" : "Aktiviraj nalog"}
          </button>
        )}
      </div>
      {!employee?.can_login && (
        <p className="adm-muted">
          Za prijavu u panel postavite lozinku u terminalu:{" "}
          <code>uv run python -m app.admin.set_password {email || "<email>"}</code>
        </p>
      )}
    </form>
  );
}

function Availability({ employeeId }: { employeeId: number }) {
  const [hours, setHours] = useState<Interval[] | null>(null);
  const [timeOff, setTimeOff] = useState<TimeOff[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await panelApi.availability(employeeId);
      setHours(data.working_hours);
      setTimeOff(data.time_off);
    } catch (e) {
      setError(errorText(e));
    }
  }, [employeeId]);

  useEffect(() => {
    load();
  }, [load]);

  if (!hours) return error ? <div className="notice error">{error}</div> : <p className="adm-muted">Učitavanje…</p>;

  return (
    <>
      <WorkingHours employeeId={employeeId} initial={hours} />
      <TimeOffList employeeId={employeeId} items={timeOff} onChange={setTimeOff} />
    </>
  );
}

function WorkingHours({ employeeId, initial }: { employeeId: number; initial: Interval[] }) {
  const [intervals, setIntervals] = useState<Interval[]>(initial);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [conflicts, setConflicts] = useState<PanelAppointment[]>([]);

  const change = (index: number, patch: Partial<Interval>) => {
    setNotice(null);
    setIntervals(intervals.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setConflicts([]);
    try {
      const saved = await panelApi.saveWorkingHours(employeeId, intervals);
      setIntervals(saved.working_hours);
      setConflicts(saved.conflicts);
      setNotice("Radno vreme je sačuvano.");
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <form className="adm-box" onSubmit={submit}>
      <h2>Radno vreme</h2>
      <p className="adm-muted">Dva intervala u istom danu znače pauzu između njih.</p>
      {error && <div className="notice error">{error}</div>}
      {notice && <div className="notice ok">{notice}</div>}
      <Conflicts items={conflicts} />
      {WEEKDAYS.map((label, weekday) => (
        <div className="adm-hours" key={weekday}>
          <span>{label}</span>
          <div className="actions">
            {intervals.map(
              (item, index) =>
                item.weekday === weekday && (
                  <span className="adm-interval" key={index}>
                    <input
                      type="time"
                      required
                      value={item.start_time}
                      onChange={(e) => change(index, { start_time: e.target.value })}
                    />
                    –
                    <input
                      type="time"
                      required
                      value={item.end_time}
                      onChange={(e) => change(index, { end_time: e.target.value })}
                    />
                    <button
                      type="button"
                      className="btn small danger"
                      aria-label={`Ukloni interval (${label})`}
                      onClick={() => {
                        setNotice(null);
                        setIntervals(intervals.filter((_, i) => i !== index));
                      }}
                    >
                      ×
                    </button>
                  </span>
                ),
            )}
            <button
              type="button"
              className="btn small"
              onClick={() => setIntervals([...intervals, { weekday, start_time: "09:00", end_time: "17:00" }])}
            >
              + interval
            </button>
          </div>
        </div>
      ))}
      <button className="btn gold">Sačuvaj radno vreme</button>
    </form>
  );
}

function TimeOffList({
  employeeId,
  items,
  onChange,
}: {
  employeeId: number;
  items: TimeOff[];
  onChange: (items: TimeOff[]) => void;
}) {
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [conflicts, setConflicts] = useState<PanelAppointment[]>([]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setConflicts([]);
    try {
      // datetime-local nema zonu: backend ga tumači kao vreme salona.
      const saved = await panelApi.addTimeOff(employeeId, { start_at: start, end_at: end, reason: reason || null });
      setConflicts(saved.conflicts);
      onChange([...items, saved.time_off].sort((a, b) => a.start_at.localeCompare(b.start_at)));
      setStart("");
      setEnd("");
      setReason("");
    } catch (e) {
      setError(errorText(e));
    }
  }

  async function remove(id: number) {
    setError(null);
    try {
      await panelApi.deleteTimeOff(id);
      onChange(items.filter((t) => t.id !== id));
      setConflicts([]);
    } catch (e) {
      setError(errorText(e));
    }
  }

  const when = (iso: string) => `${formatShortDay(iso)} ${formatTime(iso)}`;

  return (
    <form className="adm-box adm-form" onSubmit={submit}>
      <h2>Odmori i odsustva</h2>
      {error && <div className="notice error">{error}</div>}
      <Conflicts items={conflicts} />
      {items.length === 0 && <p className="adm-muted">Nema zakazanih odsustava.</p>}
      {items.map((t) => (
        <div className="adm-row" key={t.id}>
          <span>
            {when(t.start_at)} → {when(t.end_at)}
            {t.reason ? ` · ${t.reason}` : ""}
          </span>
          <button type="button" className="btn small danger" onClick={() => remove(t.id)}>
            Obriši
          </button>
        </div>
      ))}
      <label className="adm-field">
        Od
        <input type="datetime-local" required value={start} onChange={(e) => setStart(e.target.value)} />
      </label>
      <label className="adm-field">
        Do
        <input type="datetime-local" required value={end} onChange={(e) => setEnd(e.target.value)} />
      </label>
      <label className="adm-field">
        Razlog (opciono)
        <input maxLength={255} value={reason} onChange={(e) => setReason(e.target.value)} />
      </label>
      <button className="btn gold">Dodaj odsustvo</button>
    </form>
  );
}

function Conflicts({ items }: { items: PanelAppointment[] }) {
  if (items.length === 0) return null;
  return (
    <div className="notice">
      <strong>Ovi termini su pogođeni i nisu otkazani.</strong> Po potrebi ih otkažite iz rasporeda.
      <ul>
        {items.map((a) => (
          <li key={a.id}>
            {formatWhen(a.start_at)} · {a.customer_name} · {a.customer_phone ?? a.customer_email} · {a.booking_reference}
          </li>
        ))}
      </ul>
    </div>
  );
}
