import WaitlistOffer from "@/components/WaitlistOffer";

export const metadata = { title: "Slobodan termin - The Cut", robots: { index: false } };

export default async function WaitlistPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return (
    <div className="manage-wrap">
      <div className="manage-top">
        <div className="container">
          <header className="site">
            <a className="brand" href="/">
              <span className="brand-mark">✂</span> The Cut
            </a>
            <a className="outline-btn" href="/">
              ← Nazad na sajt
            </a>
          </header>
        </div>
      </div>
      <main className="manage-main">
        <div className="container">
          <WaitlistOffer token={token} />
        </div>
      </main>
    </div>
  );
}
