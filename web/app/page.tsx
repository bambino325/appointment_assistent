import ChatWidget from "@/components/ChatWidget";
import ScrollToChat from "@/components/ScrollToChat";
import { api, Service } from "@/lib/api";
import { formatPrice, serviceName, servicePhoto } from "@/lib/format";

// Usluge se uvek čitaju sveže iz baze (cena ili trajanje mogu da se promene u panelu).
export const dynamic = "force-dynamic";

async function loadServices(): Promise<Service[] | null> {
  try {
    return (await api.services()).services;
  } catch {
    return null; // API nije dostupan: sajt i dalje radi, bez kartica usluga
  }
}

const FEATURES = [
  { icon: "◷", title: "Brzo zakazivanje", text: "Slobodni termini u realnom vremenu" },
  { icon: "♟", title: "Više frizera", text: "Izaberite frizera po želji" },
  { icon: "▦", title: "Lako upravljanje", text: "Pomerite ili otkažite termin" },
  { icon: "♧", title: "Obaveštenja", text: "Potvrda i link stižu na email" },
];

export default async function Home() {
  const services = await loadServices();

  return (
    <>
      <div className="hero-wrap">
        <div className="container">
          <header className="site">
            <a className="brand" href="#">
              <span className="brand-mark">✂</span> The Cut
            </a>
            <nav className="main" aria-label="Glavna navigacija">
              <a href="#">Početna</a>
              <a href="#usluge">Usluge</a>
              <a href="#o-nama">O nama</a>
              <a href="#kontakt">Kontakt</a>
            </nav>
            <ScrollToChat className="outline-btn">▦ Zakaži termin</ScrollToChat>
          </header>
          <section className="hero">
            <div className="hero-copy">
              <div className="eyebrow">Tvoj stil. Tvoje vreme.</div>
              <h1 className="title">
                Izgledaj odlično.
                <br />
                <span>Osećaj se sjajno.</span>
              </h1>
              <p>
                Zakažite šišanje ili brijanje brade bez zvanja. Recite asistentu šta vam treba, a on će
                pronaći termin koji vam odgovara.
              </p>
              <ScrollToChat className="gold-btn">
                ▦ Započni zakazivanje <span>→</span>
              </ScrollToChat>
            </div>
            <ChatWidget />
          </section>
        </div>
      </div>

      <section className="features" id="o-nama">
        <div className="container feature-grid">
          {FEATURES.map((f) => (
            <div className="feature" key={f.title}>
              <span className="feature-icon">{f.icon}</span>
              <div>
                <strong>{f.title}</strong>
                <small>{f.text}</small>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="services" id="usluge">
        <div className="container">
          <div className="section-title">
            <h2>Naše usluge</h2>
            <p>Vrhunska nega prilagođena vama</p>
          </div>
          {services === null && (
            <p className="empty-note">Usluge trenutno nisu dostupne. Zakazivanje kroz chat radi čim se server pokrene.</p>
          )}
          <div className="service-grid">
            {services?.map((s) => (
              <article className="service" key={s.id}>
                <div className="service-photo">{servicePhoto(s.name)}</div>
                <div className="service-body">
                  <h3>{serviceName(s.name)}</h3>
                  <div className="service-meta">{s.duration_minutes} min · Bilo koji slobodan frizer</div>
                  <div className="service-bottom">
                    <span className="price">{formatPrice(s.price_eur)}</span>
                    <ScrollToChat
                      className="small-btn"
                      prompt={`Želim da zakažem: ${serviceName(s.name).toLowerCase()}`}
                    >
                      Rezerviši
                    </ScrollToChat>
                  </div>
                </div>
              </article>
            ))}
          </div>
        </div>
      </section>

      <footer className="site" id="kontakt">
        <div className="container footer-row">
          <a className="brand" href="#">
            <span className="brand-mark">✂</span> <span style={{ color: "#fff" }}>The Cut</span>
          </a>
          <div className="footer-links">
            <a href="#">Privatnost</a>
            <a href="#">Uslovi</a>
            <a href="mailto:hello@example.com">Kontakt</a>
          </div>
          <span className="copyright">© 2026 The Cut · Demo koncept</span>
        </div>
      </footer>
    </>
  );
}
