import { useEffect, useState } from "react";
import { AlertCircle, Database, RefreshCw, Search } from "lucide-react";
import { api, DataCheck, DataKey, DataSourceStatus } from "./api";

const STATUS: Record<DataSourceStatus, [string, string]> = {
  ok: ["ok", "Working"], empty: ["empty", "No data"], withheld: ["empty", "Withheld"], unavailable: ["missing", "Unavailable"],
  error: ["missing", "Error"], not_configured: ["partial", "Needs a key"], not_applicable: ["na", "Not applicable"],
};

/** What every source answered for one ticker, grouped as the analysts use them. */
export function DataCheckTable({ check }: { check: DataCheck }) {
  const groups = [...new Set(check.sources.map((row) => row.group))];
  const broken = check.sources.filter((row) => ["unavailable", "error", "not_configured"].includes(row.status));
  return <div className="data-check">
    <p className={`data-check-summary ${broken.length ? "warn" : "good"}`}><strong>{check.ticker}</strong> is read as a {check.kind === "etf" ? "fund" : check.kind}: {check.working} of {check.applicable} sources that apply to it returned data.{broken.length > 0 && ` Not working: ${broken.map((row) => row.label.toLowerCase()).join(", ")}.`}</p>
    {groups.map((group) => <div key={group} className="data-check-group"><span className="eyebrow">{group.toUpperCase()}</span><dl>{check.sources.filter((row) => row.group === group).map((row) => <div key={row.id} title={row.detail}><dt>{row.label}</dt><dd className={`coverage-${STATUS[row.status][0]}`}>{STATUS[row.status][1]}<small>{row.status === "ok" ? ` · ${row.chars.toLocaleString()} characters · ${row.seconds.toFixed(1)}s` : row.status === "not_applicable" ? "" : ` · ${row.detail.replace(/^</, "").slice(0, 260)}`}</small></dd></div>)}</dl></div>)}
  </div>;
}

/** A ticker field and button that ask every source for that ticker. */
export function DataCheckForm({ initial = "NVDA", date }: { initial?: string; date?: string }) {
  const [ticker, setTicker] = useState(initial), [check, setCheck] = useState<DataCheck | null>(null), [busy, setBusy] = useState(false), [error, setError] = useState("");
  useEffect(() => { setTicker(initial); setCheck(null); }, [initial]);
  const run = async () => { if (!ticker.trim()) return; setBusy(true); setError(""); try { setCheck(await api.checkData(ticker.trim(), date)); } catch (e) { setCheck(null); setError(e instanceof Error ? e.message : "The sources could not be checked"); } finally { setBusy(false); } };
  return <div className="data-check-form"><div><input value={ticker} onChange={(e) => setTicker(e.target.value.toUpperCase())} onKeyDown={(e) => { if (e.key === "Enter") run(); }} placeholder="NVDA, NXT.AX, VAS.AX, BTC-USD" aria-label="Ticker to check" /><button className="secondary-button" onClick={run} disabled={busy}>{busy ? <RefreshCw className="spin" size={14} /> : <Search size={14} />} {busy ? "Asking every source…" : "Check data sources"}</button></div>{error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}{check && <DataCheckTable check={check} />}</div>;
}

/** Settings: the optional data keys, and a check of every source for a ticker. */
export function DataSourcesCard({ onSaved }: { onSaved: () => void }) {
  const [keys, setKeys] = useState<DataKey[]>([]), [editing, setEditing] = useState<string | null>(null), [value, setValue] = useState(""), [message, setMessage] = useState("");
  const load = () => api.dataSources().then((data) => setKeys(data.keys)).catch((e) => setMessage(e.message));
  useEffect(() => { load(); }, []);
  const save = async (name: string) => { try { await api.saveSecret(name, value.trim()); setEditing(null); setValue(""); setMessage(`${name} saved. It is used from the next run.`); await load(); onSaved(); } catch (e) { setMessage(e instanceof Error ? e.message : "The key could not be saved"); } };
  return <section className="settings-card wide data-sources-card"><div className="settings-title"><div><Database size={18} /><div><h2>Data sources</h2><p>Prices, fundamentals, filings, news and social data come from free public sources that need no key. These optional keys add what the free sources cannot give.</p></div></div></div>
    {message && <div className="settings-message">{message}</div>}
    <div className="data-keys">{keys.map((key) => <article key={key.name} className={key.configured ? "ready" : ""}><header><i /><strong>{key.name}</strong><span>{key.configured ? "Connected" : "Optional"}</span></header><p>{key.unlocks}.</p><small>{key.how}</small><div className="data-key-fields">{key.env.map((name) => editing === name ? <div className="secret-editor" key={name}><input autoFocus type={name.includes("AGENT") ? "text" : "password"} value={value} onChange={(e) => setValue(e.target.value)} placeholder={name} autoComplete="off" /><button onClick={() => save(name)} disabled={!value.trim()}>Save</button><button onClick={() => { setEditing(null); setValue(""); }}>Cancel</button></div> : <button className="row-action" key={name} onClick={() => { setEditing(name); setValue(""); }}>{key.configured ? "Replace" : "Add"} {name}</button>)}</div></article>)}</div>
    <div className="divider" /><h3 className="data-check-title">Check a ticker</h3><p className="muted">Asks every source for one instrument, as an analysis would, and shows what each returned. Use it when a report looks thin, or before a long run.</p>
    <DataCheckForm />
  </section>;
}
