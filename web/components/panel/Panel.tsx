"use client";

import { FormEvent, useEffect, useState } from "react";
import { errorText, onSessionExpired, panelApi, PanelUser, session } from "@/lib/panel";
import Schedule from "@/components/panel/Schedule";
import Services from "@/components/panel/Services";
import Staff from "@/components/panel/Staff";

type Tab = "schedule" | "services" | "staff";

const TABS: { id: Tab; label: string }[] = [
  { id: "schedule", label: "Raspored" },
  { id: "services", label: "Usluge" },
  { id: "staff", label: "Osoblje" },
];

export default function Panel() {
  const [user, setUser] = useState<PanelUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [tab, setTab] = useState<Tab>("schedule");

  useEffect(() => {
    onSessionExpired(() => setUser(null));
    if (!session.get()) {
      setChecking(false);
      return;
    }
    panelApi
      .me()
      .then(setUser)
      .catch(() => {})
      .finally(() => setChecking(false));
  }, []);

  function logout() {
    session.clear();
    setUser(null);
    setTab("schedule");
  }

  return (
    <div className="manage-wrap">
      <div className="manage-top">
        <div className="container">
          <header className="site">
            <a className="brand" href="/">
              <span className="brand-mark">✂</span> The Cut
            </a>
            {user && (
              <div className="adm-user">
                <span>
                  {user.first_name} · {user.role === "admin" ? "admin" : "frizer"}
                </span>
                <button className="outline-btn" onClick={logout}>
                  Odjava
                </button>
              </div>
            )}
          </header>
        </div>
      </div>
      <main className="adm-main">
        <div className="container">
          {checking ? (
            <p className="adm-muted">Učitavanje…</p>
          ) : !user ? (
            <Login onLogin={setUser} />
          ) : (
            <>
              {user.role === "admin" && (
                <nav className="adm-tabs">
                  {TABS.map((t) => (
                    <button key={t.id} className={`btn ${tab === t.id ? "gold" : ""}`} onClick={() => setTab(t.id)}>
                      {t.label}
                    </button>
                  ))}
                </nav>
              )}
              {tab === "schedule" && <Schedule user={user} />}
              {tab === "services" && <Services />}
              {tab === "staff" && <Staff />}
            </>
          )}
        </div>
      </main>
    </div>
  );
}

function Login({ onLogin }: { onLogin: (user: PanelUser) => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setWorking(true);
    setError(null);
    try {
      const result = await panelApi.login(email, password);
      session.set(result.token);
      onLogin(result.user);
    } catch (e) {
      setError(errorText(e));
      setWorking(false);
    }
  }

  return (
    <form className="panel adm-login" onSubmit={submit}>
      <h1>Prijava za osoblje</h1>
      <p className="sub">Panel je namenjen frizerima i vlasniku salona.</p>
      {error && <div className="notice error">{error}</div>}
      <label className="adm-field">
        Email
        <input type="email" required autoComplete="username" value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <label className="adm-field">
        Lozinka
        <input
          type="password"
          required
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      <button className="btn gold" disabled={working}>
        Prijavi se
      </button>
    </form>
  );
}
