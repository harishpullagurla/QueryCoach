import { useTheme } from "../lib/theme";

const colors = [
  ["Ink", "#0C1522"], ["Navy", "#172538"], ["Blue", "#286FB9"],
  ["Sky", "#68A6DF"], ["Teal", "#328F9F"], ["Slate", "#60758C"],
  ["Success", "#168052"], ["Warning", "#926313"],
];

function ThemeSample({ mode }: { mode: "dark" | "light" }) {
  return (
    <section className="qc-style-theme" data-theme={mode}>
      <h2>{mode === "dark" ? "Dark theme" : "Light theme"}</h2>
      <div className="qc-style-swatches">
        {colors.map(([name, hex]) => <div key={name}><span style={{ background: hex }} /><small>{name}</small></div>)}
      </div>
      <div className="qc-style-color-roles">
        <div><span>Navigation</span><b>Brand, routes, primary action</b></div>
        <div><span>Surfaces</span><b>Panels, tables, forms</b></div>
        <div><span>Data</span><b>Charts, plans, status</b></div>
      </div>
      <div className="qc-style-sample-grid">
        <article className="qc-style-card"><h3>Operational Panel</h3><p>Layered hairline surfaces with restrained elevation and clear hierarchy.</p><button className="qc-btn qc-btn-primary">Primary action</button> <button className="qc-btn">Secondary</button></article>
        <article className="qc-style-card"><h3>Semantic Status</h3><p><span className="qc-badge qc-badge-success">Recommended</span> <span className="qc-badge qc-badge-warning">Optional</span> <span className="qc-badge qc-badge-danger">Failed</span></p><p>Estimated <span className="qc-tag qc-tag-est">planner cost</span> · Measured <span className="qc-tag qc-tag-meas">milliseconds</span></p></article>
        <article className="qc-style-card"><h3>Chart Sample</h3><div className="qc-style-chart"><i style={{ height: "38%" }} /><i style={{ height: "72%" }} /><i style={{ height: "55%" }} /><i style={{ height: "88%" }} /><i style={{ height: "64%" }} /></div></article>
      </div>
    </section>
  );
}

export function StyleGuidePage() {
  const { theme, toggleTheme } = useTheme();
  return (
    <main className="qc-style-guide">
      <header>
        <div>
          <span className="qc-kicker">Developer preview</span>
          <h1>QueryCoach Blue</h1>
          <p>Plus Jakarta Sans + Inter + JetBrains Mono, calm operational palette, controls, badges, and chart colors.</p>
        </div>
        <button className="qc-btn qc-btn-secondary" onClick={toggleTheme}>
          Toggle app theme · {theme}
        </button>
      </header>
      <ThemeSample mode="dark" />
      <ThemeSample mode="light" />
    </main>
  );
}
