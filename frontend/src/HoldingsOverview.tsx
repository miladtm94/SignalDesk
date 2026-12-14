import { ArrowDownWideNarrow, ArrowUpNarrowWide, Layers, RefreshCw } from "lucide-react";
import { parseTimestamp } from "./shared";
import type { HoldingsOverview, OverviewPosition, OverviewSummary, OverviewWindow } from "./api";

const WINDOWS: OverviewWindow[] = ["1W", "1M", "3M", "YTD", "1Y"];
const UNASSIGNED = "Unassigned";
const money = (value: number | null | undefined, currency?: string) => typeof value === "number" ? `${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}${currency ? ` ${currency}` : ""}` : "—";
const signedMoney = (value: number | null | undefined, currency?: string) => typeof value === "number" ? `${value > 0 ? "+" : value < 0 ? "−" : ""}${money(Math.abs(value), currency)}` : "—";
export const pct = (value: number | null | undefined, digits = 1) => {
  if (typeof value !== "number") return "—";
  const shown = Number(value.toFixed(digits));   // -0.2 at no decimals is 0, not "-0"
  return shown === 0 ? `${(0).toFixed(digits)}%` : `${shown > 0 ? "+" : ""}${shown.toFixed(digits)}%`;
};
export const tone = (value: number | null | undefined) => typeof value !== "number" || Math.abs(value) < 0.005 ? "" : value > 0 ? "up" : "down";

/** The key a saved position has in the overview: ticker and account, as the Holdings table lists it. */
export const positionKey = (ticker: string, account: string | null | undefined) => `${ticker.trim().toUpperCase()}|${account?.trim() || UNASSIGNED}`;

function Tile({ title, summary, currency, consolidated = false }: { title: string; summary: OverviewSummary; currency: string; consolidated?: boolean }) {
  const cashOnly = summary.positions === 0;
  return <article className={`account-tile ${consolidated ? "consolidated" : ""}`}>
    <header><span>{title}</span>{!consolidated && summary.weight !== null && <b>{summary.weight.toFixed(1)}%</b>}</header>
    <strong>{money(summary.value)}<small> {currency}</small></strong>
    {cashOnly ? <p className="tile-line">Cash only</p> : <>
      <p className="tile-line"><span>Today</span><b className={tone(summary.day_change)}>{signedMoney(summary.day_change)} <em>{pct(summary.day_change_pct, 2)}</em></b></p>
      <p className="tile-line"><span>Unrealised</span><b className={tone(summary.pnl)}>{signedMoney(summary.pnl)} <em>{pct(summary.pnl_pct)}</em></b></p>
      <div className="tile-returns">{WINDOWS.map((key) => <div key={key}><span>{key}</span><b className={tone(summary.returns[key])}>{pct(summary.returns[key], key === "1W" ? 1 : 0)}</b></div>)}</div>
    </>}
    <footer>{cashOnly ? "No positions" : `${summary.positions} position${summary.positions === 1 ? "" : "s"}`}{summary.cash ? ` · ${money(summary.cash)} cash` : ""}{consolidated && summary.positions > summary.priced ? ` · ${summary.positions - summary.priced} unpriced` : ""}</footer>
  </article>;
}

/** The whole book and each account: value, today's move, unrealised P/L and trailing returns, in one currency. */
export function AccountTiles({ overview, loading, error }: { overview: HoldingsOverview | null; loading: boolean; error: string }) {
  if (!overview) return <section className="account-tiles">{loading ? [0, 1, 2, 3].map((i) => <article key={i} className={`account-tile skeleton ${i === 0 ? "consolidated" : ""}`}><RefreshCw className="spin" size={14} /><span>Pricing the book…</span></article>) : <article className="account-tile consolidated"><header><span>All accounts</span></header><p className="tile-line">{error || "Save holdings to see how each account is doing."}</p></article>}</section>;
  return <><section className="account-tiles">
    <Tile title="All accounts" summary={overview.consolidated} currency={overview.currency} consolidated />
    {overview.accounts.map((account) => <Tile key={account.account} title={account.account} summary={account} currency={overview.currency} />)}
  </section><p className="tiles-note">In {overview.currency}: each price at its own day's exchange rate{Object.keys(overview.rates).length ? ` (now ${Object.entries(overview.rates).map(([code, rate]) => `1 ${code} = ${rate?.toFixed(4)} ${overview.currency}`).join(", ")})` : ""}, so currency moves count in Today and 1W–1Y. 1W–1Y are today's holdings over each period; a holding bought or listed since is left out of that period. Unrealised P/L is against your average prices, converted at today's rate: the price's gain, not the currency's move since you bought.</p>{overview.notes.map((note) => <p className="tiles-note fx-warning" key={note}>{note}</p>)}</>;
}

export type Basis = "base" | "local";
const BASIS_KEY = "signaldesk.holdings.basis", AUTO_KEY = "signaldesk.holdings.refresh";
const remembered = <T,>(key: string, ok: (value: unknown) => value is T, fallback: T): T => {
  try { const value = JSON.parse(window.localStorage.getItem(key) ?? "null"); return ok(value) ? value : fallback; } catch { return fallback; }
};
const remember = (key: string, value: unknown) => { try { window.localStorage.setItem(key, JSON.stringify(value)); } catch { /* not essential */ } };
export const loadBasis = () => remembered<Basis>(BASIS_KEY, (v): v is Basis => v === "base" || v === "local", "base");
export const loadAutoRefresh = () => remembered<number>(AUTO_KEY, (v): v is number => [0, 1, 5, 15].includes(v as number), 0);

/** Today's move and a period's return for a row, in the book's currency or the holding's own. */
export const moveOf = (position: OverviewPosition, key: "today" | OverviewWindow, basis: Basis) =>
  key === "today" ? (basis === "base" ? position.day_change_pct_base : position.day_change_pct) : (basis === "base" ? position.returns_base : position.returns)[key] ?? null;

/** Refresh now, refresh on a timer, and when the prices were last read. */
export function PriceRefresh({ refreshing, pricedAt, auto, onAuto, onRefresh, error, disabled }: { refreshing: boolean; pricedAt: string | null; auto: number; onAuto: (minutes: number) => void; onRefresh: () => void; error: string; disabled: boolean }) {
  return <div className="price-refresh"><button className="secondary-button" disabled={disabled || refreshing} onClick={onRefresh} title="Read current prices and exchange rates from Yahoo Finance"><RefreshCw size={14} className={refreshing ? "spin" : ""} /> {refreshing ? "Refreshing…" : "Refresh prices"}</button>
    <label><span>Auto</span><select value={auto} disabled={disabled} onChange={(e) => { const minutes = Number(e.target.value); remember(AUTO_KEY, minutes); onAuto(minutes); }} aria-label="Refresh prices automatically">{[[0, "Off"], [1, "Every minute"], [5, "Every 5 min"], [15, "Every 15 min"]].map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
    <span className="refresh-stamp">{error ? <b className="down">{error}</b> : pricedAt ? `Prices read ${parseTimestamp(pricedAt).toLocaleTimeString()}${auto ? ` · next in ${auto} min while this tab is open` : ""}` : ""}</span><small>Yahoo's prices run about 15–20 minutes behind the exchange while it trades.</small></div>;
}

export function BasisToggle({ value, currency, onChange }: { value: Basis; currency: string; onChange: (value: Basis) => void }) {
  const set = (next: Basis) => { remember(BASIS_KEY, next); onChange(next); };
  return <div className="basis-toggle" role="group" aria-label="Show moves in"><button className={value === "base" ? "active" : ""} onClick={() => set("base")} title={`Moves of your money in ${currency}, the exchange rate included`}>In {currency || "book currency"}</button><button className={value === "local" ? "active" : ""} onClick={() => set("local")} title="Price moves in each holding's own currency, as its chart shows them">Own currency</button></div>;
}

export type SortKey = "entered" | "pnl" | "today" | "1W" | "1M" | "3M" | "YTD" | "1Y" | "value" | "sector" | "account" | "ticker";
export type SortState = { key: SortKey; descending: boolean };
const SORTS: [SortKey, string][] = [
  ["entered", "As entered"], ["pnl", "Unrealised P/L %"], ["today", "Today %"], ["1W", "1 week %"], ["1M", "1 month %"], ["3M", "3 months %"],
  ["YTD", "Year to date %"], ["1Y", "1 year %"], ["value", "Value"], ["sector", "Sector"], ["account", "Account"], ["ticker", "Ticker"],
];
const TEXT_SORTS = new Set<SortKey>(["ticker", "sector", "account"]);
const SORT_KEY = "signaldesk.holdings.sort";

export function loadSort(): SortState {
  try {
    const saved = JSON.parse(window.localStorage.getItem(SORT_KEY) ?? "null");
    if (saved && SORTS.some(([key]) => key === saved.key)) return { key: saved.key, descending: !!saved.descending };
  } catch { /* storage can be blocked; the default stands */ }
  return { key: "entered", descending: true };
}
function saveSort(value: SortState) { try { window.localStorage.setItem(SORT_KEY, JSON.stringify(value)); } catch { /* not essential */ } }

export function SortControl({ value, onChange }: { value: SortState; onChange: (value: SortState) => void }) {
  const set = (next: SortState) => { saveSort(next); onChange(next); };
  const Icon = value.descending ? ArrowDownWideNarrow : ArrowUpNarrowWide;
  return <div className="sort-control"><label><span>Sort</span><select value={value.key} onChange={(e) => { const key = e.target.value as SortKey; set({ key, descending: !TEXT_SORTS.has(key) }); }} aria-label="Sort holdings">{SORTS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
    <button className="filter" disabled={value.key === "entered"} onClick={() => set({ ...value, descending: !value.descending })} title={value.descending ? "Highest first" : "Lowest first"} aria-label="Reverse the order"><Icon size={14} /></button></div>;
}

function measure(position: OverviewPosition | undefined, key: SortKey, basis: Basis): number | string | null {
  if (!position) return null;
  switch (key) {
    case "pnl": return position.pnl_pct;
    case "today": return moveOf(position, "today", basis);
    case "value": return position.value_base;
    case "sector": return position.sector;
    case "account": return position.account;
    case "ticker": return position.ticker;
    case "entered": return null;
    default: return moveOf(position, key, basis);
  }
}

export type HoldingGroup<T> = { label: string | null; rows: T[]; summary: { value: number; weight: number; pnl: number | null; pnl_pct: number | null; day_pct: number | null } | null };

/**
 * The rows in the chosen order; grouped under a heading with its totals when sorting by sector or account.
 * Rows without saved figures (new or edited ones) keep their place at the end, so typing never moves a row.
 */
export function sortRows<T>(rows: T[], keyOf: (row: T) => string, overview: HoldingsOverview | null, sort: SortState, basis: Basis = "base"): HoldingGroup<T>[] {
  const byKey = new Map((overview?.positions ?? []).map((p) => [positionKey(p.ticker, p.account), p]));
  if (sort.key === "entered" || !overview) return [{ label: null, rows, summary: null }];
  const sign = sort.descending ? -1 : 1;
  const compare = (a: T, b: T, key: SortKey) => {
    const x = measure(byKey.get(keyOf(a)), key, basis), y = measure(byKey.get(keyOf(b)), key, basis);
    if (x === null || y === null) return x === null ? (y === null ? 0 : 1) : -1;
    return (typeof x === "string" ? x.localeCompare(String(y)) : x - (y as number)) * sign;
  };
  if (sort.key !== "sector" && sort.key !== "account") return [{ label: null, rows: [...rows].sort((a, b) => compare(a, b, sort.key)), summary: null }];
  const groups = new Map<string, T[]>(), unsaved: T[] = [];
  rows.forEach((row) => { const position = byKey.get(keyOf(row)); if (!position) unsaved.push(row); else { const label = String(measure(position, sort.key, basis)); groups.set(label, [...(groups.get(label) ?? []), row]); } });
  const summarise = (members: T[]) => {
    const items = members.map((row) => byKey.get(keyOf(row))!).filter((p) => p.value_base !== null);
    const value = items.reduce((sum, p) => sum + (p.value_base ?? 0), 0), costed = items.filter((p) => p.cost_base !== null);
    const cost = costed.reduce((sum, p) => sum + (p.cost_base ?? 0), 0), pnl = costed.reduce((sum, p) => sum + (p.pnl_base ?? 0), 0);
    const day = items.reduce((sum, p) => sum + (p.day_change_base ?? 0), 0);   // in the book's currency, FX included
    return { value, weight: items.reduce((sum, p) => sum + (p.weight ?? 0), 0), pnl: costed.length ? pnl : null, pnl_pct: costed.length && cost ? (pnl / Math.abs(cost)) * 100 : null, day_pct: value - day ? (day / (value - day)) * 100 : null };
  };
  // Groups by name; within a group, largest holding first.
  const out: HoldingGroup<T>[] = [...groups.entries()].sort(([a], [b]) => a.localeCompare(b) * sign).map(([label, members]) => ({ label, rows: [...members].sort((a, b) => compare(a, b, "value") * (sort.descending ? 1 : -1)), summary: summarise(members) }));
  if (unsaved.length) out.push({ label: "Not saved yet", rows: unsaved, summary: null });
  return out;
}

export function GroupRow({ group, currency, columns }: { group: HoldingGroup<unknown>; currency: string; columns: number }) {
  const s = group.summary;
  return <tr className="group-row"><td colSpan={columns}><div><Layers size={13} /><strong>{group.label}</strong><span>{group.rows.length} holding{group.rows.length === 1 ? "" : "s"}</span>{s && <><span>{money(s.value, currency)} · {s.weight.toFixed(1)}% of the book</span><span className={tone(s.pnl_pct)}>Unrealised {pct(s.pnl_pct)}</span><span className={tone(s.day_pct)}>Today {pct(s.day_pct, 2)}</span></>}</div></td></tr>;
}
