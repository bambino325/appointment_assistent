import ChatWidget from "@/components/ChatWidget";
import LanguageSwitch from "@/components/LanguageSwitch";
import ScrollToChat from "@/components/ScrollToChat";
import { api, Service } from "@/lib/api";
import { formatPrice, serviceName, servicePhoto } from "@/lib/format";
import { dict } from "@/lib/i18n";
import { getLang } from "@/lib/lang";

// Usluge se uvek čitaju sveže iz baze (cena ili trajanje mogu da se promene u panelu).
export const dynamic = "force-dynamic";

async function loadServices(): Promise<Service[] | null> {
  try {
    return (await api.services()).services;
  } catch {
    return null; // API nije dostupan: sajt i dalje radi, bez kartica usluga
  }
}

export default async function Home() {
  const services = await loadServices();
  const lang = await getLang();
  const t = dict(lang);

  return (
    <>
      <div className="hero-wrap">
        <div className="container">
          <header className="site">
            <a className="brand" href="#">
              <span className="brand-mark">✂</span> The Cut
            </a>
            <nav className="main" aria-label={t.header.nav}>
              <a href="#">{t.header.home}</a>
              <a href="#usluge">{t.header.services}</a>
              <a href="#o-nama">{t.header.about}</a>
              <a href="#kontakt">{t.header.contact}</a>
            </nav>
            <div className="header-actions">
              <LanguageSwitch lang={lang} />
              <ScrollToChat className="outline-btn">{t.header.book}</ScrollToChat>
            </div>
          </header>
          <section className="hero">
            <div className="hero-copy">
              <div className="eyebrow">{t.hero.eyebrow}</div>
              <h1 className="title">
                {t.hero.titleFirst}
                <br />
                <span>{t.hero.titleSecond}</span>
              </h1>
              <p>{t.hero.text}</p>
              <ScrollToChat className="gold-btn">
                {t.hero.cta} <span>→</span>
              </ScrollToChat>
            </div>
            <ChatWidget lang={lang} />
          </section>
        </div>
      </div>

      <section className="features" id="o-nama">
        <div className="container feature-grid">
          {t.features.map((f) => (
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
            <h2>{t.services.title}</h2>
            <p>{t.services.subtitle}</p>
          </div>
          {services === null && (
            <p className="empty-note">{t.services.unavailable}</p>
          )}
          <div className="service-grid">
            {services?.map((s) => (
              <article className="service" key={s.id}>
                <div className="service-photo">{servicePhoto(s.name, lang)}</div>
                <div className="service-body">
                  <h3>{serviceName(s.name, lang)}</h3>
                  <div className="service-meta">
                    {s.duration_minutes} min · {t.services.anyBarber}
                  </div>
                  <div className="service-bottom">
                    <span className="price">{formatPrice(s.price_eur)}</span>
                    <ScrollToChat className="small-btn" service={s}>
                      {t.services.book}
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
            <a href="#">{t.footer.privacy}</a>
            <a href="#">{t.footer.terms}</a>
            <a href="mailto:hello@example.com">{t.footer.contact}</a>
          </div>
          <span className="copyright">{t.footer.demo}</span>
        </div>
      </footer>
    </>
  );
}
