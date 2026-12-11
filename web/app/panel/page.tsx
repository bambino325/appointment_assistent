import Panel from "@/components/panel/Panel";

export const metadata = { title: "Panel - The Cut", robots: { index: false } };

export default function PanelPage() {
  // Panel je samo na srpskom, bez obzira na jezik izabran na sajtu.
  return (
    <div lang="sr" style={{ display: "contents" }}>
      <Panel />
    </div>
  );
}
