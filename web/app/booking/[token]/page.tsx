import LanguageSwitch from "@/components/LanguageSwitch";
import ManageBooking from "@/components/ManageBooking";
import { dict } from "@/lib/i18n";
import { getLang } from "@/lib/lang";

export async function generateMetadata() {
  return { title: dict(await getLang()).meta.booking, robots: { index: false } };
}

export default async function BookingPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  const lang = await getLang();
  return (
    <div className="manage-wrap">
      <div className="manage-top">
        <div className="container">
          <header className="site">
            <a className="brand" href="/">
              <span className="brand-mark">✂</span> The Cut
            </a>
            <div className="header-actions">
              <LanguageSwitch lang={lang} />
              <a className="outline-btn" href="/">
                {dict(lang).header.back}
              </a>
            </div>
          </header>
        </div>
      </div>
      <main className="manage-main">
        <div className="container">
          <ManageBooking token={token} lang={lang} />
        </div>
      </main>
    </div>
  );
}
