import { ReactNode, useEffect, useRef, useState } from "react";
import { AlertCircle, ArrowRight, Check, RefreshCw } from "lucide-react";
import { api, ResolvedSymbol, SymbolMatch } from "./api";
import { formatDate } from "./shared";

export type SymbolStatus =
  | { state: "idle" }
  | { state: "checking" }
  | { state: "found"; resolved: ResolvedSymbol }
  | { state: "missing"; message: string }
  | { state: "unchecked"; message: string };

const price = (value: number) => value.toLocaleString(undefined, { maximumFractionDigits: value < 1 ? 6 : 2, minimumFractionDigits: value < 1 ? 2 : 2 });

/** Suggestions as you type: a symbol or a name, with what each match is and where it lists. */
function useMatches(query: string, enabled: boolean) {
  const [matches, setMatches] = useState<SymbolMatch[]>([]), [loading, setLoading] = useState(false);
  useEffect(() => {
    const text = query.trim();
    if (!enabled || !text) { setMatches([]); return; }
    let live = true;
    setLoading(true);
    const timer = window.setTimeout(() => api.searchSymbols(text).then((found) => { if (live) setMatches(found); }).catch(() => { if (live) setMatches([]); }).finally(() => { if (live) setLoading(false); }), 280);
    return () => { live = false; window.clearTimeout(timer); };
  }, [query, enabled]);
  return { matches, loading };
}

function MatchList({ matches, loading, active, onPick, onHover }: { matches: SymbolMatch[]; loading: boolean; active: number; onPick: (match: SymbolMatch) => void; onHover: (index: number) => void }) {
  if (!matches.length && !loading) return null;
  return <ul className="symbol-matches" role="listbox">{loading && !matches.length && <li className="symbol-loading"><RefreshCw size={12} className="spin" /> Searching Yahoo Finance…</li>}{matches.map((match, index) => <li key={match.symbol} role="option" aria-selected={index === active} className={index === active ? "active" : ""} onMouseDown={(e) => { e.preventDefault(); onPick(match); }} onMouseEnter={() => onHover(index)}><strong className="mono">{match.symbol}</strong><span className={`kind-badge kind-${match.kind}`}>{match.kind_label}</span><span className="match-name">{match.name}</span><small>{match.exchange ?? ""}</small></li>)}</ul>;
}

/** A ticker input that suggests instruments and checks the one typed has prices before anything runs on it. */
export function SymbolField({ value, assetType, onChange, onStatus, compact = false, placeholder = "NVDA, BTC-USD or a company name", ariaLabel = "Ticker", trailing }: {
  value: string; assetType?: "stock" | "crypto"; onChange: (symbol: string, assetType?: "stock" | "crypto") => void;
  onStatus?: (status: SymbolStatus) => void; compact?: boolean; placeholder?: string; ariaLabel?: string; trailing?: ReactNode;
}) {
  const [open, setOpen] = useState(false), [active, setActive] = useState(0), [status, setStatus] = useState<SymbolStatus>({ state: "idle" });
  const { matches, loading } = useMatches(value, open);
  const report = useRef(onStatus); report.current = onStatus;
  const publish = (next: SymbolStatus) => { setStatus(next); report.current?.(next); };
  useEffect(() => { setActive(0); }, [matches]);
  // The check behind the Launch button: the symbol as it will be analysed, with its last close.
  useEffect(() => {
    if (compact) return;
    const text = value.trim();
    if (!text) { publish({ state: "idle" }); return; }
    let live = true;
    publish({ state: "checking" });
    const timer = window.setTimeout(() => api.resolveSymbol(text, assetType).then((answer) => {
      if (!live) return;
      publish(answer.found ? { state: "found", resolved: answer } : { state: "missing", message: `${text.toUpperCase()} is not a symbol Yahoo Finance prices, so a run would have no data. Pick a match from the list (type a name to search), or check the suffix: .AX for the ASX, -USD for a coin.` });
    }).catch((e) => { if (live) publish({ state: "unchecked", message: e instanceof Error ? e.message : "The symbol could not be checked" }); }), 450);
    return () => { live = false; window.clearTimeout(timer); };
  }, [value, assetType, compact]);
  const pick = (match: SymbolMatch) => { onChange(match.symbol, match.asset_type); setOpen(false); };
  const keys = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (!open || !matches.length) return;
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((active + 1) % matches.length); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((active - 1 + matches.length) % matches.length); }
    else if (event.key === "Enter") { event.preventDefault(); pick(matches[active]); }
    else if (event.key === "Escape") setOpen(false);
  };
  const input = <input aria-label={ariaLabel} className={compact ? "cell-input ticker-input" : undefined} value={value} placeholder={placeholder} autoComplete="off" spellCheck={false}
    onChange={(e) => { onChange(e.target.value.toUpperCase()); setOpen(true); }} onFocus={() => value && setOpen(true)} onBlur={() => setOpen(false)} onKeyDown={keys} />;
  return <div className={`symbol-field ${compact ? "compact" : ""}`}>
    {compact ? input : <div className="symbol-box">{input}{trailing}</div>}{open && <MatchList matches={matches} loading={loading} active={active} onPick={pick} onHover={setActive} />}
    {!compact && <SymbolStatusLine status={status} typed={value} onUse={(symbol, kind) => onChange(symbol, kind)} />}
  </div>;
}

function SymbolStatusLine({ status, typed, onUse }: { status: SymbolStatus; typed: string; onUse: (symbol: string, assetType: "stock" | "crypto") => void }) {
  if (status.state === "idle") return null;
  if (status.state === "checking") return <div className="symbol-status checking"><RefreshCw size={12} className="spin" /> Checking the symbol…</div>;
  if (status.state === "missing") return <div className="symbol-status missing"><AlertCircle size={13} /> {status.message}</div>;
  if (status.state === "unchecked") return <div className="symbol-status unchecked"><AlertCircle size={13} /> Could not check the symbol ({status.message}); the run will still try it.</div>;
  const found = status.resolved, alternative = found.alternative, renamed = found.symbol !== typed.trim().toUpperCase();
  return <div className="symbol-status found">
    <div><Check size={13} /><strong className="mono">{found.symbol}</strong><span className={`kind-badge kind-${found.kind}`}>{found.kind_label}</span><span>{found.name}</span>{found.exchange && <small>· {found.exchange}</small>}<small>· last {price(found.last_close)} {found.currency ?? ""} ({formatDate(found.as_of)})</small></div>
    {renamed && <p className="symbol-note"><ArrowRight size={12} /> {typed.toUpperCase()} is analysed as <b className="mono">{found.symbol}</b>, the symbol Yahoo Finance prices it under.</p>}
    {alternative && <p className="symbol-note warn"><AlertCircle size={12} /> {found.symbol} is {found.name}, {found.kind === "etf" ? "an ETF" : `a ${found.kind_label.toLowerCase()}`}. For the coin itself ({alternative.name}, last {price(alternative.last_close)}), use <button type="button" className="link-button" onClick={() => onUse(alternative.symbol, "crypto")}>{alternative.symbol}</button>.</p>}
  </div>;
}
