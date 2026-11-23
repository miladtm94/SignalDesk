import { Fragment, useEffect, useMemo, useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Check, ChevronDown, ChevronRight, Compass, Eye, FlaskConical, Info, Microscope, Radar, RefreshCw, Sparkles, Trash2, X } from "lucide-react";
import { api, Position, ProviderResponse, ResearchModel, ScreenCandidate, ScreenCatalog, ScreenDetail, ScreenPayload, ScreenPick, ScreenRegime, ScreenSummary } from "./api";
import { loadModelDefaults, ModelFields, ModelSetup } from "./ModelSetup";
import { Report } from "./Report";
import { MiniGauge } from "./Signal";
import type { Strategy } from "./api";
import { EmptyState, formatDate, formatTimestamp, FormHeading, isPlanBilled, LoadingRows, Metric, OfflineNotice, PageHeader, providerName, ratingTone, Status, Stepper, localISODate } from "./shared";

const ACTIVE = new Set(["queued", "running"]);
const REGIME: Record<ScreenRegime["state"], { label: string; tone: string }> = {
  risk_on: { label: "Risk-on", tone: "on" }, mixed: { label: "Mixed", tone: "mixed" },
  risk_off: { label: "Risk-off", tone: "off" }, unknown: { label: "Unknown", tone: "mixed" },
};
const STANCE_TONE: Record<string, string> = { buy_zone: "buy", wait_breakout: "wait", wait_pullback: "wait", hold: "flat", take_profit: "sell", avoid: "sell" };
const VERDICT_TONE: Record<ScreenPick["verdict"], string> = { "Research now": "buy", Watchlist: "wait", Pass: "sell" };
const KIND_LABEL: Record<string, string> = { stock: "Stocks", etf: "ETFs", crypto: "Crypto", mixed: "Your own" };
const EMPTY_MODEL: ModelFields = { llm_provider: "", quick_think_llm: "", deep_think_llm: "", google_thinking_level: null, openai_reasoning_effort: null, anthropic_effort: null };

const pct = (value: number | boolean | null | undefined, digits = 0, scale = 1) => typeof value === "number" ? `${value * scale > 0 ? "+" : ""}${(value * scale).toFixed(digits)}%` : "—";
const plain = (value: number | boolean | null | undefined, digits = 1) => typeof value === "number" ? value.toFixed(digits) : "—";
const level = (value: number | null | undefined) => value === null || value === undefined ? "—" : value >= 1000 ? value.toLocaleString(undefined, { maximumFractionDigits: 0 }) : value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: value < 1 ? 4 : 2 });
const money = (value: number | boolean | null | undefined, currency?: string | null) => { if (typeof value !== "number") return "—"; const [size, unit] = Math.abs(value) >= 1e12 ? [1e12, "T"] : Math.abs(value) >= 1e9 ? [1e9, "B"] : Math.abs(value) >= 1e6 ? [1e6, "M"] : [1, ""]; return `${(value / size).toFixed(unit ? 1 : 0)}${unit}${currency ? ` ${currency}` : ""}`; };
const tone = (value: number | boolean | null | undefined) => typeof value !== "number" || value === 0 ? "" : value > 0 ? "pnl positive" : "pnl negative";
const zone = (range: [number, number] | null | undefined) => range ? `${level(range[0])}–${level(range[1])}` : "—";

/** The research request a form's model fields make. */
function researchModel(models: ModelFields, deepCustom: string, count: number, language: string): ResearchModel {
  const deep = models.deep_think_llm === "custom" ? deepCustom : models.deep_think_llm;
  return { llm_provider: models.llm_provider, deep_think_llm: deep, quick_think_llm: deep, output_language: language, google_thinking_level: models.google_thinking_level, openai_reasoning_effort: models.openai_reasoning_effort, anthropic_effort: models.anthropic_effort, count };
}

// --- launch and history ---------------------------------------------------------------------

export function ScreenerView({ onOpen, onSettings }: { onOpen: (id: string) => void; onSettings: () => void }) {
  const [catalog, setCatalog] = useState<ScreenCatalog | null>(null), [items, setItems] = useState<ScreenSummary[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState(""), [launching, setLaunching] = useState(false), [removing, setRemoving] = useState<string | null>(null);
  const [universe, setUniverse] = useState("asx_200"), [horizon, setHorizon] = useState<"swing" | "invest">("swing"), [top, setTop] = useState(25), [asOf, setAsOf] = useState("");
  const [tickers, setTickers] = useState<string[]>([]), [tickerInput, setTickerInput] = useState("");
  const [research, setResearch] = useState(false), [count, setCount] = useState(10), [language, setLanguage] = useState("English");
  const [config, setConfig] = useState<ProviderResponse | null>(null), [models, setModels] = useState<ModelFields>(EMPTY_MODEL), [savedModels, setSavedModels] = useState<Record<string, string[]>>({}), [quickCustom, setQuickCustom] = useState(""), [deepCustom, setDeepCustom] = useState("");
  const load = () => api.screens().then((value) => { setItems(value); setError(""); }).catch((e) => setError(e.message)).finally(() => setLoading(false));
  useEffect(() => { api.screenCatalog().then(setCatalog).catch((e) => setError(e.message)); load(); loadModelDefaults().then((defaults) => { setConfig(defaults.config); setSavedModels(defaults.savedModels); if (defaults.fields) setModels(defaults.fields); setLanguage(defaults.prefs.output_language); }).catch(() => undefined); }, []);
  const active = items.some((item) => ACTIVE.has(item.status) || ACTIVE.has(item.research_status ?? ""));
  useEffect(() => { if (!active) return; const timer = window.setInterval(load, 2500); return () => window.clearInterval(timer); }, [active]);
  const chosen = catalog?.universes.find((item) => item.id === universe), plan = catalog?.horizons.find((item) => item.id === horizon);
  const addTickers = (raw: string) => { const next = raw.split(/[\s,;]+/).map((item) => item.trim().toUpperCase()).filter(Boolean); if (next.length) setTickers((current) => [...new Set([...current, ...next])].slice(0, 80)); setTickerInput(""); };
  const fromWatchlist = () => api.watchlist().then((rows) => rows.length ? addTickers(rows.map((row) => row.ticker).join(",")) : setError("Your watchlist is empty: add tickers from a screen's results.")).catch((e) => setError(e.message));
  const fromHoldings = () => api.portfolio().then((book) => book.positions.length ? addTickers(book.positions.map((row) => row.ticker).join(",")) : setError("No holdings are saved yet.")).catch((e) => setError(e.message));
  const ready = !research || !!config?.providers.some((item) => item.id === models.llm_provider && item.configured);
  const launch = async () => {
    setError(""); setLaunching(true);
    const payload: ScreenPayload = { universe, horizon, tickers: universe === "custom" ? tickers : [], top, as_of: asOf || null, research: research ? researchModel(models, deepCustom, count, language) : null };
    try { const result = await api.createScreen(payload); onOpen(result.screen_id); } catch (e) { setError(e instanceof Error ? e.message : "The screen could not be started"); } finally { setLaunching(false); }
  };
  const remove = async (item: ScreenSummary) => { setRemoving(item.id); try { await api.deleteScreen(item.id); setItems((current) => current.filter((row) => row.id !== item.id)); } catch (e) { setError(e instanceof Error ? e.message : "The screen could not be removed"); } finally { setRemoving(null); } };
  const groups = useMemo(() => { const out: Record<string, ScreenCatalog["universes"]> = {}; (catalog?.universes ?? []).forEach((item) => { (out[item.kind] ??= []).push(item); }); return out; }, [catalog]);
  const past = !!asOf && asOf < localISODate();

  return <><PageHeader eyebrow="WHERE TO SPEND RESEARCH" title="Screener" copy="A full analysis takes minutes and a few hundred thousand tokens per ticker. Rank a whole market first, on numbers alone, then send only the names whose trend, setup and fundamentals already line up." />
    <section className="hero-grid"><div className="launch-card">
      <FormHeading step="01" title="Universe" hint={chosen?.description} />
      {catalog ? <div className="universe-groups">{Object.entries(groups).map(([kind, list]) => <div key={kind}><span className="universe-kind">{KIND_LABEL[kind] ?? kind}</span><div className="universe-tiles">{list.map((item) => <button key={item.id} className={universe === item.id ? "selected" : ""} onClick={() => setUniverse(item.id)}><strong>{item.label}</strong><small>{item.market === "au" ? "ASX" : item.market === "us" ? "US" : item.market === "crypto" ? "24/7" : "Any market"}</small></button>)}</div></div>)}</div> : <LoadingRows />}
      {universe === "custom" && <><div className="ticker-chips screen-tickers">{tickers.map((item) => <span key={item}>{item}<button onClick={() => setTickers(tickers.filter((value) => value !== item))} aria-label={`Remove ${item}`}><X size={12} /></button></span>)}<input value={tickerInput} onChange={(e) => setTickerInput(e.target.value.toUpperCase())} onKeyDown={(e) => { if (["Enter", ",", " "].includes(e.key)) { e.preventDefault(); addTickers(tickerInput); } else if (e.key === "Backspace" && !tickerInput && tickers.length) setTickers(tickers.slice(0, -1)); }} onBlur={() => addTickers(tickerInput)} placeholder={tickers.length ? "Add ticker" : "NVDA, NXT.AX, BTC-USD, VAS.AX"} aria-label="Add ticker" /></div><div className="screen-fill"><button className="link-button" onClick={fromHoldings}>Add my holdings</button><button className="link-button" onClick={fromWatchlist}>Add my watchlist</button><span>Each name is ranked against its own market, so a short list still gets meaningful percentiles.</span></div></>}

      <div className="divider" /><FormHeading step="02" title="Time horizon" hint={plan ? `Held ${plan.holding}` : undefined} />
      <div className="horizon-tiles">{(catalog?.horizons ?? []).map((item) => <button key={item.id} className={horizon === item.id ? "selected" : ""} onClick={() => setHorizon(item.id)}><strong>{item.label}</strong><span>Held {item.holding}</span><small>{item.id === "swing" ? "Leaders in an uptrend, at a weekly buy zone or about to break out, with the reward worth the risk." : "Quality businesses that are growing, reasonably priced and in a long-term uptrend."}</small></button>)}</div>

      <div className="divider" /><FormHeading step="03" title="Shortlist" hint="How many to rank, and as of when" />
      <div className="window-row"><label><span>Candidates to show</span><div className="cadence">{[10, 15, 25, 40].map((value) => <button key={value} className={top === value ? "active" : ""} onClick={() => setTop(value)}>{value}</button>)}</div></label><label><span>As of (blank = now)</span><input type="date" value={asOf} max={localISODate()} onChange={(e) => setAsOf(e.target.value)} /></label><div className="screen-asof">{past ? <><Info size={13} /><span>A past date re-runs the screen on the prices known then and shows what its picks did over the next 21 and 63 sessions: a check of the method, not a signal.</span></> : <span className="muted">Leave blank to screen the latest close. Pick a past date to test how the method would have done.</span>}</div></div>

      <div className="divider" /><FormHeading step="04" title="Deep research on the shortlist" hint="Optional · one model call" />
      <label className={`research-toggle ${research ? "on" : ""}`}><input type="checkbox" checked={research} onChange={(e) => setResearch(e.target.checked)} /><span className="check">{research && <Check size={12} />}</span><div><strong>Have the model triage the top candidates</strong><small>It reads each one's numbers, weekly setup, fundamentals, consensus and the last two weeks of news, then says which deserve a full analysis now, which to watch and which to pass on. You can also ask for this after the screen.</small></div></label>
      {research && <><ModelSetup config={config} value={models} savedModels={savedModels} quickCustom={quickCustom} deepCustom={deepCustom} onQuickCustom={setQuickCustom} onDeepCustom={setDeepCustom} onChange={setModels} onSettings={onSettings} /><div className="depth-row"><Stepper label="Candidates to research" value={count} onChange={setCount} min={3} max={Math.min(catalog?.research_max ?? 15, top)} /><p className="muted">Only the deep model is used. {isPlanBilled(models.llm_provider) ? "One call against your plan's limits." : "About one analyst turn of tokens."}</p></div></>}

      {error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}
      <div className="launch-footer"><span className="muted">{past ? "Prices only: no model, no fundamentals." : research ? "Ranking takes seconds; the research step a minute or two." : "No model is called: a screen is free and repeatable."}</span><button className="primary-button" disabled={launching || !catalog || !ready || (universe === "custom" && !tickers.length)} onClick={launch}>{launching ? <RefreshCw className="spin" size={15} /> : <Radar size={15} />} Run screen</button></div>
    </div>
    <aside className="estimate-card screen-method"><span className="eyebrow">HOW IT RANKS</span><h3>{plan?.label ?? "Screen"}</h3>
      {plan && <ul className="weight-list">{Object.entries(plan.weights).map(([key, weight]) => <li key={key}><span>{FACTOR_COPY[key]?.[0] ?? key}</span><b>{Math.round(weight * 100)}%</b><small>{FACTOR_COPY[key]?.[1]}</small></li>)}</ul>}
      <p>Each score is a percentile inside the universe screened, so 80 means better than 80% of it. Funds and coins report no company figures, so their long-term score is momentum, trend and stability.</p>
      <p>The market's regime is shown with every screen: the same setup fails more often when most of the market is in a downtrend.</p>
    </aside></section>

    <section className="table-card"><div className="table-toolbar"><div><h2>Screens</h2><span>{items.length} saved · open one to see its shortlist or research it</span></div></div>
      {loading ? <LoadingRows /> : items.length ? <div className="run-table-wrap"><table className="run-table"><thead><tr><th>Universe</th><th>Horizon</th><th>As of</th><th>Market</th><th>Top of the list</th><th>Research</th><th>Status</th><th>Actions</th></tr></thead><tbody>{items.map((item) => <tr key={item.id}>
        <td><button className="ticker-link" onClick={() => onOpen(item.id)}>{item.universe_label}</button><small>{item.universe === "custom" ? `${item.params.tickers?.length ?? 0} tickers` : item.screened ? `${item.screened} screened` : formatTimestamp(item.created_at)}</small></td>
        <td><strong>{item.horizon === "swing" ? "Swing" : "Long-term"}</strong><small>Top {item.params.top}</small></td>
        <td>{item.as_of ? formatDate(item.as_of) : "—"}{item.params.as_of && <small>past-dated check</small>}</td>
        <td>{item.regime ? <span className={`regime-chip regime-${REGIME[item.regime].tone}`}>{REGIME[item.regime].label}</span> : "—"}</td>
        <td className="leaders">{item.leaders.length ? item.leaders.join(" · ") : item.progress?.stage ?? "—"}</td>
        <td>{item.research_status ? <Status value={item.research_status} /> : <span className="muted">Not asked</span>}</td>
        <td><Status value={item.status} /></td>
        <td><button className="remove-run" disabled={ACTIVE.has(item.status) || ACTIVE.has(item.research_status ?? "") || removing === item.id} onClick={() => remove(item)} title="Remove screen">{removing === item.id ? <RefreshCw className="spin" size={14} /> : <Trash2 size={14} />}<span>Remove</span></button></td>
      </tr>)}</tbody></table></div> : !error && <EmptyState title="No screens yet" copy="Pick a market and a horizon above. A screen reads prices for the whole universe and ranks it in seconds." action="Run the first screen" onAction={launch} compact />}
      {error && !items.length && <OfflineNotice message={error} />}
    </section></>;
}

const FACTOR_COPY: Record<string, [string, string]> = {
  strength: ["Relative strength", "3, 6, 9 and 12-month returns, the last quarter counted twice"],
  trend: ["Trend quality", "Above rising 50/150/200-day averages, near the 52-week high"],
  setup: ["Weekly setup", "Where price sits against its swing zones, reward against risk, volatility tightening"],
  accumulation: ["Accumulation", "Volume on up days against down days"],
  quality: ["Quality", "Returns on equity and assets, margins, low debt"],
  growth: ["Growth", "Revenue and earnings growth, forward against trailing EPS"],
  value: ["Value", "Earnings, free-cash-flow and EBITDA yields"],
  momentum: ["Momentum", "12-month return skipping the last month, above the 200-day average"],
  stability: ["Stability", "Lower volatility, shallower drawdowns"],
};

// --- one screen ------------------------------------------------------------------------------

export function ScreenView({ screenId, onBack, onAnalyze, onOpenRun, onSettings }: { screenId: string; onBack: () => void; onAnalyze: (ticker: string, kind: string, strategy?: Strategy) => void; onOpenRun: (id: string) => void; onSettings: () => void }) {
  const [held, setHeld] = useState<Map<string, number>>(new Map());
  const [screen, setScreen] = useState<ScreenDetail | null>(null), [error, setError] = useState(""), [filter, setFilter] = useState("all"), [open, setOpen] = useState<string | null>(null), [watched, setWatched] = useState<Set<string>>(new Set()), [asking, setAsking] = useState(false);
  const load = () => api.screen(screenId).then((value) => { setScreen(value); setError(""); }).catch((e) => setError(e.message));
  useEffect(() => { load(); api.watchlist().then((rows) => setWatched(new Set(rows.map((row) => row.ticker)))).catch(() => undefined); api.portfolio().then((book) => setHeld(heldUnits(book.positions))).catch(() => undefined); }, [screenId]);
  const busy = !!screen && (ACTIVE.has(screen.status) || ACTIVE.has(screen.research_status ?? ""));
  useEffect(() => { if (!busy) return; const timer = window.setInterval(load, 1500); return () => window.clearInterval(timer); }, [busy, screenId]);
  const toggleWatch = async (ticker: string) => { const next = new Set(watched); try { if (next.has(ticker)) { await api.unwatch(ticker); next.delete(ticker); } else { await api.watch(ticker, screen ? `From the ${screen.universe_label} ${screen.horizon} screen of ${screen.as_of ?? ""}` : ""); next.add(ticker); } setWatched(next); } catch (e) { setError(e instanceof Error ? e.message : "The watchlist could not be changed"); } };
  if (!screen) return error ? <OfflineNotice message={error} /> : <LoadingRows />;
  const result = screen.result, swing = screen.horizon === "swing", strategy: Strategy = swing ? "swing" : "long_term";
  const analyze = (ticker: string, kind: string) => onAnalyze(ticker, kind, strategy);
  const picks = new Map((screen.research?.picks ?? []).map((pick) => [pick.ticker, pick]));
  const candidates = (result?.candidates ?? []).filter((candidate) => filter === "all" ? true : filter === "buy" ? candidate.structure?.stance === "buy_zone" : filter === "breakout" ? candidate.structure?.stance === "wait_breakout" : filter === "clean" ? candidate.flags.length === 0 : filter === "research" ? picks.get(candidate.symbol)?.verdict === "Research now" : true);
  const counts = { buy: result?.candidates.filter((c) => c.structure?.stance === "buy_zone").length ?? 0, breakout: result?.candidates.filter((c) => c.structure?.stance === "wait_breakout").length ?? 0, clean: result?.candidates.filter((c) => !c.flags.length).length ?? 0, research: [...picks.values()].filter((pick) => pick.verdict === "Research now").length };
  const regime = result?.regime, labels = result?.component_labels ?? {};

  return <><PageHeader eyebrow={`${screen.horizon === "swing" ? "SWING" : "LONG-TERM"} SCREEN${result ? ` · AS OF ${formatDate(result.as_of).toUpperCase()}` : ""}`} title={screen.universe_label} copy={result ? `${result.screened} of ${result.members} instruments ranked for a position held ${result.holding}.` : "Ranking the universe…"} action={<button className="secondary-button" onClick={onBack}><ArrowLeft size={15} /> All screens</button>} />
    {error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}
    {ACTIVE.has(screen.status) && <section className="screen-progress"><RefreshCw className="spin" size={16} /><div><strong>{screen.progress?.stage ?? "Starting"}…</strong>{!!screen.progress?.total && <div className="mini-progress"><span style={{ width: `${Math.min(100, (screen.progress.done / screen.progress.total) * 100)}%` }} /></div>}<small>Prices for the whole universe are read in a few batched requests; nothing is sent to a model.</small></div></section>}
    {screen.status === "failed" && <div className="failure-banner"><AlertCircle size={16} /><div><strong>The screen did not finish</strong><span>{screen.error_message}</span></div></div>}

    {result && regime && <section className={`regime-banner regime-${REGIME[regime.state].tone}`}><div className="regime-state"><Compass size={18} /><div><span>MARKET REGIME · {regime.benchmark}</span><strong>{REGIME[regime.state].label}</strong></div></div><p>{regime.text}</p><dl><div><dt>Above 200-day</dt><dd>{regime.breadth_above_200 === null ? "—" : `${Math.round(regime.breadth_above_200)}%`}</dd></div><div><dt>Above 50-day</dt><dd>{regime.breadth_above_50 === null ? "—" : `${Math.round(regime.breadth_above_50)}%`}</dd></div><div><dt>Near 52w highs / lows</dt><dd>{regime.near_highs} / {regime.near_lows}</dd></div><div><dt>Benchmark 3 months</dt><dd className={tone(regime.benchmark_ret_3m)}>{pct(regime.benchmark_ret_3m, 1, 100)}</dd></div></dl></section>}

    {result?.validation && <section className="table-card outcome-card"><div className="table-toolbar"><div><h2>What the picks did next</h2><span>The top {result.top} as of {formatDate(result.as_of)}, against the universe they were picked from</span></div></div><div className="run-table-wrap"><table className="run-table"><thead><tr><th>Held for</th><th>Picks, average</th><th>Picks, median</th><th>Universe median</th><th>Edge</th><th>Picks that rose</th><th>Picks beating the median</th></tr></thead><tbody>{Object.values(result.validation).map((row) => <tr key={row.sessions}><td><strong>{row.sessions} sessions</strong><small>{row.picks} picks · {row.universe} in the universe</small></td><td className={tone(row.picks_mean)}>{pct(row.picks_mean, 1)}</td><td className={tone(row.picks_median)}>{pct(row.picks_median, 1)}</td><td>{pct(row.universe_median, 1)}</td><td><strong className={tone(row.picks_median - row.universe_median)}>{pct(row.picks_median - row.universe_median, 1)}</strong></td><td>{Math.round(row.picks_positive)}%</td><td>{Math.round(row.picks_beating_median)}%</td></tr>)}</tbody></table></div><p className="outcome-note"><Info size={12} /> One date is one sample. Run several dates across different markets before trusting or doubting the method.</p></section>}

    {result && <ResearchPanel screen={screen} asking={asking} setAsking={setAsking} onAsked={load} onAnalyze={analyze} onSettings={onSettings} />}

    {result && <section className="table-card"><div className="table-toolbar"><div><h2>Shortlist</h2><span>{candidates.length} of {result.candidates.length} shown · click a row for the detail behind its score</span></div><div className="filter-chips">{([["all", `All ${result.candidates.length}`], ...(swing ? [["buy", `In buy zone ${counts.buy}`], ["breakout", `Near breakout ${counts.breakout}`]] : []), ["clean", `No flags ${counts.clean}`], ...(picks.size ? [["research", `Research now ${counts.research}`]] : [])] as [string, string][]).map(([id, label]) => <button key={id} className={filter === id ? "active" : ""} onClick={() => setFilter(id)}>{label}</button>)}</div></div>
      <div className="run-table-wrap"><table className="run-table screen-table"><thead><tr><th>#</th><th>Instrument</th><th>Score</th><th>Signal</th>{swing ? <><th>3m / 12m</th><th>Weekly setup</th><th>Levels</th></> : <><th>Fwd P/E · ROE</th><th>Growth</th><th>12m · trend</th></>}<th>Flags</th><th>Research</th></tr></thead><tbody>{candidates.map((candidate) => { const analysis = screen.analyses[candidate.symbol], pick = picks.get(candidate.symbol), expanded = open === candidate.symbol, m = candidate.metrics, s = candidate.structure; return <Fragment key={candidate.symbol}>
        <tr className={expanded ? "focused-row" : ""} onClick={() => setOpen(expanded ? null : candidate.symbol)}>
          <td className="rank-cell"><span>{expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}{candidate.rank}</span></td>
          <td><strong className="mono">{candidate.symbol}</strong>{held.has(candidate.symbol) && <span className="held-chip" title="In your saved holdings">Held {held.get(candidate.symbol)!.toLocaleString(undefined, { maximumFractionDigits: 2 })}</span>}<small>{candidate.name}{candidate.sector ? ` · ${candidate.sector}` : candidate.kind !== "stock" ? ` · ${candidate.kind === "etf" ? "ETF" : "Crypto"}` : ""}</small></td>
          <td><div className="score-cell"><strong>{candidate.score.toFixed(0)}</strong><div className="score-bars" title={Object.entries(candidate.components).map(([key, value]) => `${labels[key] ?? key} ${value === null ? "n/a" : Math.round(value)}`).join(" · ")}>{Object.entries(candidate.components).map(([key, value]) => <i key={key} style={{ height: `${Math.max(8, value ?? 0)}%`, opacity: value === null ? .25 : 1 }} />)}</div></div></td>
          <td>{candidate.signal ? <MiniGauge signal={candidate.signal} /> : "—"}</td>
          {swing ? <>
            <td className="returns-cell"><span className={tone(m.ret_3m)}>{pct(m.ret_3m, 0, 100)}</span> / <span className={tone(m.ret_12m)}>{pct(m.ret_12m, 0, 100)}</span><small>{pct(m.pct_from_high, 0)} from high</small></td>
            <td>{s ? <span className={`stance-chip stance-${STANCE_TONE[s.stance] ?? "flat"}`}>{s.label}</span> : "—"}{s?.reward_risk !== null && s?.reward_risk !== undefined && <small>Reward {s.reward_risk.toFixed(1)}× risk</small>}</td>
            <td className="levels-cell"><small>Buy {zone(s?.buy_zone)}</small><small>Target {zone(s?.target)}</small><small>Stop {level(s?.invalidation)}</small></td>
          </> : <>
            <td><strong>{plain(m.forward_pe, 0)}</strong> · {pct(m.roe, 0, 100).replace("+", "")}<small>{money(candidate.market_cap, candidate.currency)}</small></td>
            <td><span className={tone(m.revenue_growth)}>{pct(m.revenue_growth, 0, 100)}</span> rev<small>{pct(m.earnings_growth, 0, 100)} earnings</small></td>
            <td><span className={tone(m.ret_12m)}>{pct(m.ret_12m, 0, 100)}</span><small>{m.above_200 === null ? "—" : m.above_200 ? "Above 200-day" : "Below 200-day"}</small></td>
          </>}
          <td className="flags-cell">{candidate.flags.length ? candidate.flags.map((flag) => <span key={flag}>{flag}</span>) : <span className="clean">None</span>}</td>
          <td className="research-cell" onClick={(e) => e.stopPropagation()}>{pick && <span className={`stance-chip stance-${VERDICT_TONE[pick.verdict]}`}>{pick.verdict}</span>}{analysis ? <button className="link-button" onClick={() => onOpenRun(analysis.run_id)}><span className={`rating ${ratingTone(analysis.rating)}`}>{analysis.rating ?? analysis.status}</span> {formatDate(analysis.trade_date)}</button> : null}<div><button className="row-action" onClick={() => analyze(candidate.symbol, candidate.kind)}><FlaskConical size={12} /> Analyze</button><button className={`row-action ${watched.has(candidate.symbol) ? "on" : ""}`} onClick={() => toggleWatch(candidate.symbol)} title={watched.has(candidate.symbol) ? "Remove from watchlist" : "Add to watchlist"}><Eye size={12} /> {watched.has(candidate.symbol) ? "Watching" : "Watch"}</button></div></td>
        </tr>
        {expanded && <tr className="screen-detail"><td colSpan={10}><CandidateDetail candidate={candidate} labels={labels} pick={pick} /></td></tr>}
      </Fragment>; })}</tbody></table></div>
      {result.notes.map((note) => <p className="outcome-note" key={note}><Info size={12} /> {note}</p>)}
    </section>}
  </>;
}

function CandidateDetail({ candidate, labels, pick }: { candidate: ScreenCandidate; labels: Record<string, string>; pick?: ScreenPick }) {
  const m = candidate.metrics, s = candidate.structure;
  const facts: [string, string][] = [
    ["Price", `${level(candidate.price)} ${candidate.currency ?? ""}`], ["Market cap", money(candidate.market_cap, candidate.currency)],
    ["1m / 3m / 6m / 12m", [m.ret_1m, m.ret_3m, m.ret_6m, m.ret_12m].map((value) => pct(value, 0, 100)).join(" / ")],
    ["Strength rank", plain(m.strength_rank, 0)], ["Trend checks", `${m.checks_passed ?? "—"} of ${m.checks_total ?? "—"}`],
    ["Against 50-day", pct(m.pct_vs_50, 0)], ["Daily range (ATR)", typeof m.atr_pct === "number" ? `${m.atr_pct.toFixed(1)}%` : "—"],
    ["Volatility, a year", typeof m.volatility === "number" ? `${m.volatility.toFixed(0)}%` : "—"], ["Worst drawdown, a year", pct(m.drawdown, 0)],
    ["Traded a day", money(m.dollar_volume, candidate.currency)], ["Up / down volume", plain(m.up_down_volume, 2)],
  ];
  if (candidate.kind === "stock") facts.push(["P/E · forward", `${plain(m.pe, 0)} · ${plain(m.forward_pe, 0)}`], ["ROE · op. margin", `${pct(m.roe, 0, 100)} · ${pct(m.operating_margin, 0, 100)}`], ["Revenue · earnings growth", `${pct(m.revenue_growth, 0, 100)} · ${pct(m.earnings_growth, 0, 100)}`], ["Debt to equity", typeof m.debt_to_equity === "number" ? `${m.debt_to_equity.toFixed(0)}%` : "—"], ["Free-cash-flow yield", pct(m.fcf_yield, 1, 100)], ["Analysts · mean target", `${plain(m.analysts, 0)} · ${pct(m.analyst_upside, 0)}`], ["Next earnings", candidate.next_earnings ? formatDate(candidate.next_earnings) : "—"]);
  return <div className="candidate-detail">
    <div className="component-bars">{candidate.signal && <div className="signal-mini-factors"><span className="eyebrow">SIGNAL · {candidate.signal.zone.toUpperCase()} {candidate.signal.score > 0 ? "+" : ""}{candidate.signal.score}</span>{candidate.signal.factors.map((factor) => <div key={factor.key}><span>{factor.label}</span><b className={factor.value > 0 ? "positive" : factor.value < 0 ? "negative" : ""}>{factor.reading}</b></div>)}</div>}{Object.entries(candidate.components).map(([key, value]) => <div key={key}><span>{labels[key] ?? key}</span><div className="bar"><span style={{ width: `${value ?? 0}%` }} /></div><b>{value === null ? "n/a" : Math.round(value)}</b></div>)}{candidate.reasons.length > 0 && <p>{candidate.reasons.join(" · ")}</p>}</div>
    <div className="candidate-facts"><dl>{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl></div>
    <div className="candidate-setup">{s ? <><span className="eyebrow">WEEKLY SETUP · {s.trend.toUpperCase()} WEEKLY, {s.monthly_trend.toUpperCase()} MONTHLY</span><p>{s.new_money}</p><dl><div><dt>Buy zone</dt><dd>{zone(s.buy_zone)}</dd></div><div><dt>First target</dt><dd>{zone(s.target)}</dd></div><div><dt>Invalidation</dt><dd>{level(s.invalidation)}</dd></div><div><dt>Trigger</dt><dd>{level(s.trigger)}</dd></div></dl></> : <p className="muted">No weekly structure could be read for this instrument.</p>}
      {pick && <div className="pick-note"><span className="eyebrow">MODEL TRIAGE · CONVICTION {pick.conviction}/5</span><p>{pick.thesis}</p><p><b>Plan.</b> {pick.plan}</p></div>}
      {candidate.forward && <div className="pick-note"><span className="eyebrow">WHAT IT DID NEXT</span><p>{Object.entries(candidate.forward).map(([key, value]) => `${key.replace("d", "")} sessions ${pct(value, 1)}`).join(" · ")}</p></div>}
    </div>
  </div>;
}

function ResearchPanel({ screen, asking, setAsking, onAsked, onAnalyze, onSettings }: { screen: ScreenDetail; asking: boolean; setAsking: (value: boolean) => void; onAsked: () => void; onAnalyze: (ticker: string, kind: string) => void; onSettings: () => void }) {
  const [config, setConfig] = useState<ProviderResponse | null>(null), [models, setModels] = useState<ModelFields>(EMPTY_MODEL), [savedModels, setSavedModels] = useState<Record<string, string[]>>({}), [quickCustom, setQuickCustom] = useState(""), [deepCustom, setDeepCustom] = useState(""), [count, setCount] = useState(10), [language, setLanguage] = useState("English"), [error, setError] = useState(""), [sending, setSending] = useState(false), [raw, setRaw] = useState(false);
  useEffect(() => { if (!asking) return; loadModelDefaults().then((defaults) => { setConfig(defaults.config); setSavedModels(defaults.savedModels); if (defaults.fields) setModels(defaults.fields); setLanguage(defaults.prefs.output_language); }).catch((e) => setError(e.message)); }, [asking]);
  const research = screen.research, status = screen.research_status, kinds = new Map((screen.result?.candidates ?? []).map((candidate) => [candidate.symbol, candidate.kind]));
  const send = async () => { setSending(true); setError(""); try { await api.researchScreen(screen.id, researchModel(models, deepCustom, count, language)); setAsking(false); onAsked(); } catch (e) { setError(e instanceof Error ? e.message : "The research could not be started"); } finally { setSending(false); } };
  const running = ACTIVE.has(status ?? "");
  return <section className="table-card research-card"><div className="table-toolbar"><div><h2><Microscope size={16} /> Deep research on the shortlist</h2><span>{research ? `${research.symbols.length} candidates read by ${research.model ?? "the model"}${research.provider ? ` · ${providerName(research.provider)}` : ""}${research.completed_at ? ` · ${formatTimestamp(research.completed_at)}` : ""}` : "One model call over the top candidates' numbers, setups, fundamentals and two weeks of news"}</span></div>{!running && screen.status === "completed" && <button className="secondary-button" onClick={() => setAsking(!asking)}>{asking ? <X size={14} /> : <Sparkles size={14} />} {asking ? "Cancel" : research ? "Research again" : "Research the shortlist"}</button>}</div>
    {asking && <div className="research-form"><ModelSetup config={config} value={models} savedModels={savedModels} quickCustom={quickCustom} deepCustom={deepCustom} onQuickCustom={setQuickCustom} onDeepCustom={setDeepCustom} onChange={setModels} onSettings={onSettings} /><div className="depth-row"><Stepper label="Candidates to research" value={count} onChange={setCount} min={3} max={Math.min(15, screen.result?.candidates.length ?? 15)} /><button className="primary-button" disabled={sending || !models.llm_provider} onClick={send}>{sending ? <RefreshCw className="spin" size={15} /> : <Microscope size={15} />} Start research</button></div><p className="muted">Only the deep model is used. {screen.result?.past ? "This screen is past-dated, so the model sees its numbers only, not today's news." : ""}</p>{error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}</div>}
    {running && <div className="screen-progress inline"><RefreshCw className="spin" size={16} /><div><strong>{screen.progress?.stage ?? "Gathering evidence"}…</strong>{!!screen.progress?.total && <div className="mini-progress"><span style={{ width: `${Math.min(100, (screen.progress.done / screen.progress.total) * 100)}%` }} /></div>}<small>News and profiles are read for each candidate, then the model reads them all in one call.</small></div></div>}
    {status === "failed" && <div className="failure-banner"><AlertCircle size={16} /><div><strong>The research step failed; the ranking above is unaffected</strong><span>{screen.research_error}</span></div></div>}
    {research && !running && (research.picks && !raw ? <><div className="pick-grid">{research.picks.map((pick, index) => <article key={pick.ticker} className={`pick-card pick-${VERDICT_TONE[pick.verdict]}`}><header><span className="pick-rank">{index + 1}</span><strong className="mono">{pick.ticker}</strong><span className={`stance-chip stance-${VERDICT_TONE[pick.verdict]}`}>{pick.verdict}</span><span className="conviction" title={`Conviction ${pick.conviction} of 5`}>{[1, 2, 3, 4, 5].map((dot) => <i key={dot} className={dot <= pick.conviction ? "on" : ""} />)}</span></header><p>{pick.thesis}</p><dl><div><dt>Catalysts</dt><dd>{pick.catalysts}</dd></div><div><dt>Risks</dt><dd>{pick.risks}</dd></div><div><dt>Plan</dt><dd>{pick.plan}</dd></div></dl>{pick.verdict !== "Pass" && <button className="link-button" onClick={() => onAnalyze(pick.ticker, kinds.get(pick.ticker) ?? "stock")}>Run the full analysis <ArrowRight size={12} /></button>}</article>)}</div><button className="link-button" onClick={() => setRaw(true)}>Read the full write-up, with the market view and summary</button></> : <><div className="research-markdown"><Report markdown={research.markdown} /></div>{research.picks && <button className="link-button" onClick={() => setRaw(false)}>Back to the cards</button>}</>)}
    {!research && !running && !asking && status !== "failed" && <p className="muted research-empty">Not researched yet. The ranking is numbers only: it cannot see an officer leaving, a guidance cut or an offering announced last week. The research step can.</p>}
  </section>;
}

/** Units held per symbol across accounts, from the saved book. */
function heldUnits(positions: Position[]) {
  const out = new Map<string, number>();
  positions.forEach((row) => { const symbol = row.ticker.toUpperCase(); out.set(symbol, (out.get(symbol) ?? 0) + row.quantity); });
  return out;
}
