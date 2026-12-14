import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Check, ChevronDown, ChevronRight, Download, FlaskConical, Info, Layers, Lightbulb, ListChecks, Radar, RefreshCw, ShieldAlert, Sparkles, Stethoscope, Trash2, Wallet, X } from "lucide-react";
import { ColorType, createChart, IChartApi, LineSeries, LineStyle, Time } from "lightweight-charts";
import { api, PositionAdvice, ProviderResponse, ReviewAdvice, ReviewAnalytics, ReviewCatalog, ReviewDetail, ReviewHolding, ReviewModelPayload, ReviewOrder, ReviewPayload, ReviewRiskProfile, ReviewSummary, SavedPortfolio, Strategy } from "./api";
import { loadModelDefaults, ModelFields, ModelSetup } from "./ModelSetup";
import { Report } from "./Report";
import { rememberedStrategy, StrategyPicker, strategyName } from "./Signal";
import { EmptyState, formatDate, formatTimestamp, FormHeading, isPlanBilled, LoadingRows, Metric, OfflineNotice, PageHeader, providerName, ratingTone, Status } from "./shared";

const ACTIVE = new Set(["queued", "running"]);
const EMPTY_MODEL: ModelFields = { llm_provider: "", quick_think_llm: "", deep_think_llm: "", google_thinking_level: null, openai_reasoning_effort: null, anthropic_effort: null };
const ACTION_TONE: Record<string, string> = { Buy: "buy", Add: "buy", Hold: "flat", Trim: "wait", Sell: "sell" };
const STANCE_TONE: Record<string, string> = { buy_zone: "buy", wait_breakout: "wait", wait_pullback: "wait", hold: "flat", take_profit: "sell", avoid: "sell" };
const SERIES: Record<string, { label: string; color: string; width: 1 | 2 | 3; dashed?: boolean }> = {
  portfolio: { label: "Your holdings", color: "#173f35", width: 3 }, blended: { label: "Blended benchmark", color: "#c9902f", width: 2, dashed: true },
  SPY: { label: "S&P 500", color: "#4f7ec2", width: 1 }, QQQ: { label: "Nasdaq 100", color: "#8a6fc9", width: 1 }, "STW.AX": { label: "ASX 200", color: "#3f8f5a", width: 1 },
  ACWI: { label: "World", color: "#8f9c97", width: 1 }, "BTC-USD": { label: "Bitcoin", color: "#e08a3c", width: 1 },
};
const GRADE_TONE: Record<string, string> = { A: "good", B: "good", C: "fair", D: "poor", E: "poor" };

const pct = (value: number | null | undefined, digits = 1) => typeof value === "number" ? `${value > 0 ? "+" : ""}${value.toFixed(digits)}%` : "—";
const plainPct = (value: number | null | undefined, digits = 1) => typeof value === "number" ? `${value.toFixed(digits)}%` : "—";
const tone = (value: number | null | undefined) => typeof value !== "number" || value === 0 ? "" : value > 0 ? "pnl positive" : "pnl negative";
const money = (value: number | null | undefined, currency?: string | null, digits = 0) => typeof value === "number" ? `${value.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits })}${currency ? ` ${currency}` : ""}` : "—";
const signedMoney = (value: number | null | undefined, currency?: string | null) => typeof value === "number" ? `${value > 0 ? "+" : ""}${money(value, currency)}` : "—";
const level = (value: number | null | undefined) => value === null || value === undefined ? "—" : value >= 1000 ? value.toLocaleString(undefined, { maximumFractionDigits: 0 }) : value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: value < 1 ? 4 : 2 });
const zone = (range: [number, number] | null | undefined) => range ? `${level(range[0])}–${level(range[1])}` : "—";
const fraction = (value: number | null | undefined, digits = 0) => typeof value === "number" ? pct(value * 100, digits) : "—";
const units = (value: number | null | undefined) => typeof value === "number" ? `${value > 0 ? "+" : ""}${value.toLocaleString(undefined, { maximumFractionDigits: Math.abs(value) < 1 ? 4 : 2 })}` : "—";

/** The advice request a form's model fields make. */
function adviceModel(models: ModelFields, quickCustom: string, deepCustom: string, language: string, tier: "deep" | "quick"): ReviewModelPayload {
  const deep = models.deep_think_llm === "custom" ? deepCustom : models.deep_think_llm, quick = models.quick_think_llm === "custom" ? quickCustom : models.quick_think_llm;
  return { llm_provider: models.llm_provider, deep_think_llm: deep, quick_think_llm: quick || deep, output_language: language, google_thinking_level: models.google_thinking_level, openai_reasoning_effort: models.openai_reasoning_effort, anthropic_effort: models.anthropic_effort, position_tier: tier };
}

function TierPicker({ value, onChange, holdings }: { value: "deep" | "quick"; onChange: (value: "deep" | "quick") => void; holdings: number }) {
  return <div className="horizon-tiles review-tiers">
    <button type="button" className={value === "deep" ? "selected" : ""} onClick={() => onChange("deep")}><strong>Careful</strong><span>Deep model for every holding</span><small>{holdings ? `${holdings} holding reviews and one plan: ${holdings + 1} deep-model calls.` : "One deep-model call per holding, and one for the plan."}</small></button>
    <button type="button" className={value === "quick" ? "selected" : ""} onClick={() => onChange("quick")}><strong>Faster</strong><span>Quick model per holding</span><small>The quick model reviews each holding; the deep model still writes the plan.</small></button>
  </div>;
}

// --- launch and history ---------------------------------------------------------------------

export function ReviewsView({ onOpen, onSettings, onHoldings }: { onOpen: (id: string) => void; onSettings: () => void; onHoldings: () => void }) {
  const [catalog, setCatalog] = useState<ReviewCatalog | null>(null), [book, setBook] = useState<SavedPortfolio | null>(null), [items, setItems] = useState<ReviewSummary[]>([]), [loading, setLoading] = useState(true), [error, setError] = useState(""), [launching, setLaunching] = useState(false), [removing, setRemoving] = useState<string | null>(null);
  const remembered = rememberedStrategy();
  const [strategy, setStrategy] = useState<Strategy | null>(remembered.strategy ?? "position"), [allowShort, setAllowShort] = useState(remembered.allow_short), [profile, setProfile] = useState<ReviewRiskProfile["id"]>("balanced"), [currency, setCurrency] = useState(""), [notes, setNotes] = useState("");
  const [advise, setAdvise] = useState(true), [tier, setTier] = useState<"deep" | "quick">("deep"), [language, setLanguage] = useState("English");
  const [config, setConfig] = useState<ProviderResponse | null>(null), [models, setModels] = useState<ModelFields>(EMPTY_MODEL), [savedModels, setSavedModels] = useState<Record<string, string[]>>({}), [quickCustom, setQuickCustom] = useState(""), [deepCustom, setDeepCustom] = useState("");
  const load = () => api.reviews().then((value) => { setItems(value); setError(""); }).catch((e) => setError(e.message)).finally(() => setLoading(false));
  useEffect(() => {
    api.reviewCatalog().then((value) => { setCatalog(value); setCurrency((current) => current || value.book_currency || "AUD"); }).catch((e) => setError(e.message));
    api.portfolio().then(setBook).catch(() => setBook(null)); load();
    loadModelDefaults().then((defaults) => { setConfig(defaults.config); setSavedModels(defaults.savedModels); if (defaults.fields) setModels(defaults.fields); setLanguage(defaults.prefs.output_language); }).catch(() => undefined);
  }, []);
  const active = items.some((item) => ACTIVE.has(item.status) || ACTIVE.has(item.advice_status ?? ""));
  useEffect(() => { if (!active) return; const timer = window.setInterval(load, 2500); return () => window.clearInterval(timer); }, [active]);
  const positions = book?.configured ? new Set(book.positions.map((p) => p.ticker.toUpperCase())).size : 0;
  const ready = !advise || !!config?.providers.some((item) => item.id === models.llm_provider && item.configured);
  const chosen = catalog?.risk_profiles.find((item) => item.id === profile);
  const launch = async () => {
    setError(""); setLaunching(true);
    const payload: ReviewPayload = { currency: /^[A-Z]{3}$/.test(currency) ? currency : null, strategy, risk_profile: profile, allow_short: allowShort, notes: notes.trim() || null, advice: advise ? adviceModel(models, quickCustom, deepCustom, language, tier) : null };
    try { const result = await api.createReview(payload); onOpen(result.review_id); } catch (e) { setError(e instanceof Error ? e.message : "The review could not be started"); } finally { setLaunching(false); }
  };
  const remove = async (item: ReviewSummary) => { setRemoving(item.id); try { await api.deleteReview(item.id); setItems((current) => current.filter((row) => row.id !== item.id)); } catch (e) { setError(e instanceof Error ? e.message : "The review could not be removed"); } finally { setRemoving(null); } };

  return <><PageHeader eyebrow="PORTFOLIO REVIEW" title="Review my portfolio" copy="Every holding judged the way a portfolio manager would: the book's health and performance against the market first, on numbers alone, then a careful review of each position and one plan for the whole book — what to sell, trim, add or buy, sized to your cash." />
    {book && !positions && <div className="symbol-fix-banner"><Wallet size={16} /><div><strong>{book.configured ? "The saved book has no positions" : "No holdings saved yet"}</strong><span>A review works on the holdings saved on the Holdings page, synced from IBKR or entered by hand.</span></div><button className="secondary-button" onClick={onHoldings}>Open Holdings</button></div>}
    <section className="hero-grid"><div className="launch-card">
      <FormHeading step="01" title="Your horizon" hint="Each holding is judged over this holding period" />
      <StrategyPicker value={strategy} allowShort={allowShort} onChange={(value) => { setStrategy(value.strategy); setAllowShort(value.allow_short); }} />
      <div className="divider" /><FormHeading step="02" title="Risk profile" hint={chosen ? `Single names up to ${chosen.max_position}% · funds ${chosen.max_position * 3}% · one correlated group ${chosen.max_cluster}%` : undefined} />
      <div className="universe-tiles profile-tiles">{(catalog?.risk_profiles ?? []).map((item) => <button key={item.id} className={profile === item.id ? "selected" : ""} onClick={() => setProfile(item.id)}><strong>{item.label}</strong><small>{item.max_position}% a name · risk ≤ {item.max_vol_ratio}× market</small><span>{item.description}</span></button>)}</div>
      <div className="divider" /><FormHeading step="03" title="About you" hint="Optional · the advisers read it" />
      <div className="review-about"><label><span>Report in</span><div className="currency-pick"><input value={currency} maxLength={3} onChange={(e) => setCurrency(e.target.value.toUpperCase())} placeholder="AUD" aria-label="Report currency" />{["AUD", "USD"].map((code) => <button key={code} className={currency === code ? "active" : ""} onClick={() => setCurrency(code)}>{code}</button>)}</div><small>Every amount and return, benchmarks included, is converted at the day's rate.</small></label><label className="review-notes"><span>Goals and constraints</span><textarea value={notes} maxLength={1200} onChange={(e) => setNotes(e.target.value)} placeholder="e.g. Saving a house deposit for 2028, so keep 100K AUD in cash. No more than a third in US tech. Happy to hold through drawdowns in ETFs." /></label></div>
      <div className="divider" /><FormHeading step="04" title="Expert advice" hint={advise ? `${positions + 1} model calls` : "Off · numbers only"} />
      <label className={`research-toggle ${advise ? "on" : ""}`}><input type="checkbox" checked={advise} onChange={(e) => setAdvise(e.target.checked)} /><span className="check">{advise && <Check size={12} />}</span><div><strong>Review every holding and write the plan</strong><small>Each holding gets its own careful review over its numbers, weekly setup, fundamentals, consensus, analyst actions, two weeks of news and the desk's last analysis of it. A portfolio manager then reconciles them into one fundable plan with exact trades, a cash plan and opportunities. Without it, the review is the health and performance numbers only, free and in seconds.</small></div></label>
      {advise && <><ModelSetup config={config} value={models} savedModels={savedModels} quickCustom={quickCustom} deepCustom={deepCustom} onQuickCustom={setQuickCustom} onDeepCustom={setDeepCustom} onChange={setModels} onSettings={onSettings} /><TierPicker value={tier} onChange={setTier} holdings={positions} /></>}
      {error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}
      <div className="launch-footer"><span className="muted">{advise ? `Measuring takes seconds; the advice a few minutes${isPlanBilled(models.llm_provider) ? `, on your ${providerName(models.llm_provider)}'s limits` : ""}.` : "No model is called: the numbers are free and repeatable."}</span><button className="primary-button" disabled={launching || !positions || !ready || (advise && ((models.deep_think_llm === "custom" && !deepCustom.trim()) || (tier === "quick" && models.quick_think_llm === "custom" && !quickCustom.trim())))} onClick={launch}>{launching ? <RefreshCw className="spin" size={15} /> : <Stethoscope size={15} />} Review my portfolio</button></div>
    </div>
    <aside className="estimate-card screen-method"><span className="eyebrow">WHAT IT CHECKS</span><h3>{positions ? `${positions} holding${positions === 1 ? "" : "s"}` : "Your book"}</h3>
      <ul className="weight-list">{([["Concentration", "Every holding against your limit; funds may be three times a single name"], ["Hidden overlap", "Holdings that move together (daily correlation ≥ 0.7) counted as one bet"], ["Risk vs market", "Volatility, worst fall, beta and each holding's share of the risk"], ["Trend and setups", "Above the 200-day? Below its weekly invalidation?"], ["Cash", "Enough to act on, not so much it lies idle, for your horizon"], ["Benchmarks", "S&P 500, Nasdaq 100, ASX 200, world, Bitcoin and a blend of your own markets, all in your currency"]] as [string, string][]).map(([label, copy]) => <li key={label}><span>{label}</span><b><Check size={12} /></b><small>{copy}</small></li>)}</ul>
      <p>Performance is today's holdings carried back over each window: the console knows positions, not trades. Your cost-basis P/L is the record of what you paid.</p>
    </aside></section>

    <section className="table-card review-history"><div className="table-toolbar"><div><h2>Reviews</h2><span>{items.length} saved · each keeps the book as it was reviewed</span></div></div>
      {loading ? <LoadingRows /> : items.length ? <div className="run-table-wrap"><table className="run-table"><thead><tr><th>Reviewed</th><th>Value</th><th>Health</th><th>1 year vs blend</th><th>Plan</th><th>Advice</th><th>Status</th><th>Actions</th></tr></thead><tbody>{items.map((item) => <tr key={item.id}>
        <td><button className="ticker-link" onClick={() => onOpen(item.id)}>{item.as_of ? formatDate(item.as_of) : formatTimestamp(item.created_at)}</button><small>{strategyName(item.params.strategy)?.label ?? "No horizon"} · {item.params.risk_profile ?? "balanced"}</small></td>
        <td><strong>{money(item.value, item.currency)}</strong><small>{item.positions ?? "—"} holdings</small></td>
        <td>{item.score !== null ? <span className={`grade-chip grade-${GRADE_TONE[item.grade ?? "C"]}`}>{item.grade} · {item.score}</span> : "—"}</td>
        <td><span className={tone(item.return_1y)}>{pct(item.return_1y)}</span><small>blend {pct(item.benchmark_1y)}</small></td>
        <td className="leaders">{Object.keys(item.actions).length ? Object.entries(item.actions).map(([action, count]) => `${count} ${action}`).join(" · ") : item.progress?.stage ?? "—"}</td>
        <td>{item.advice_status ? <Status value={item.advice_status} /> : <span className="muted">Numbers only</span>}</td>
        <td><Status value={item.status} /></td>
        <td><button className="remove-run" disabled={ACTIVE.has(item.status) || ACTIVE.has(item.advice_status ?? "") || removing === item.id} onClick={() => remove(item)} title="Remove review">{removing === item.id ? <RefreshCw className="spin" size={14} /> : <Trash2 size={14} />}<span>Remove</span></button></td>
      </tr>)}</tbody></table></div> : !error && <EmptyState title="No reviews yet" copy="Choose your horizon and risk profile above. The numbers take seconds; the advice a few minutes." action="Review my portfolio" onAction={launch} compact />}
      {error && !items.length && <OfflineNotice message={error} />}
    </section></>;
}

// --- one review ------------------------------------------------------------------------------

export function ReviewView({ reviewId, onBack, onAnalyze, onOpenRun, onSettings, onScreener }: { reviewId: string; onBack: () => void; onAnalyze: (ticker: string) => void; onOpenRun: (id: string) => void; onSettings: () => void; onScreener: () => void }) {
  const [review, setReview] = useState<ReviewDetail | null>(null), [error, setError] = useState(""), [open, setOpen] = useState<string | null>(null);
  const load = () => api.review(reviewId).then((value) => { setReview(value); setError(""); }).catch((e) => setError(e.message));
  useEffect(() => { load(); }, [reviewId]);
  const busy = !!review && (ACTIVE.has(review.status) || ACTIVE.has(review.advice_status ?? ""));
  useEffect(() => { if (!busy) return; const timer = window.setInterval(load, 1500); return () => window.clearInterval(timer); }, [busy, reviewId]);
  if (!review) return error ? <OfflineNotice message={error} /> : <LoadingRows />;
  const a = review.analytics, advice = review.advice, base = a?.currency ?? review.params.currency ?? "";
  const advised = new Map((advice?.positions ?? []).map((p) => [p.ticker, p]));
  const orders = new Map((advice?.sizing?.orders ?? []).map((o) => [o.ticker, o]));
  const oneYear = a?.performance.windows.find((w) => w.key === "1Y");

  return <><PageHeader eyebrow={`PORTFOLIO REVIEW${a ? ` · AS OF ${formatDate(a.as_of).toUpperCase()}` : ""}`} title="Your book, reviewed" copy={a ? `${a.totals.priced} holdings and cash, in ${base}, for a ${strategyName(a.strategy)?.label.toLowerCase() ?? "position"} horizon on a ${a.limits.label.toLowerCase()} risk profile.` : "Measuring the book…"} action={<div className="header-actions">{a && <a className="secondary-button" href={`/api/reviews/${review.id}/report.md`}><Download size={14} /> Markdown</a>}<button className="secondary-button" onClick={onBack}><ArrowLeft size={15} /> All reviews</button></div>} />
    {error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}
    {ACTIVE.has(review.status) && <Progress stage={review.progress?.stage} done={review.progress?.done} total={review.progress?.total} copy="Prices for every holding, the benchmarks and exchange rates come in one batched download; no model is called." />}
    {review.status === "failed" && <div className="failure-banner"><AlertCircle size={16} /><div><strong>The book could not be measured</strong><span>{review.error_message}</span></div></div>}
    {a && <>
      <section className="metric-grid"><Metric label={`Book value · ${base}`} value={money(a.totals.value)} detail={`${money(a.totals.invested)} invested · ${plainPct(a.totals.cash_pct)} cash${a.totals.day_change !== null ? ` · ${signedMoney(a.totals.day_change)} last session` : ""}`} /><Metric label="Unrealised P/L" value={signedMoney(a.totals.pnl)} detail={`${pct(a.totals.pnl_pct)} on ${money(a.totals.cost)} cost, at today's rates`} /><Metric label="1 year · your holdings" value={pct(oneYear?.portfolio)} detail={`Blended benchmark ${pct(oneYear?.blended)} · excess ${pct(a.risk.excess_1y)}`} /><Metric label="Health" value={`${a.health.grade} · ${a.health.score}`} detail={`${a.health.flags.filter((f) => f.severity === "high").length} serious · ${a.health.flags.filter((f) => f.severity === "medium").length} to watch`} /></section>
      {a.unpriced.length > 0 && <div className="symbol-fix-banner"><AlertCircle size={16} /><div><strong>Left out of every figure</strong><span>{a.unpriced.map((u) => u.error).join(" ")}</span></div></div>}
      <HealthCard a={a} />
      <AdvicePanel review={review} onAsked={load} onAnalyze={onAnalyze} onSettings={onSettings} onScreener={onScreener} />
      <PerformanceCard a={a} />
      <AllocationCard a={a} />
      <section className="table-card review-holdings"><div className="table-toolbar"><div><h2>Holdings</h2><span>{a.holdings.length} positions by value · click a row for the detail and the advice behind it</span></div></div>
        <div className="run-table-wrap"><table className="run-table review-table"><thead><tr><th>Holding</th><th>Weight · limit</th><th>Value</th><th>Unrealised</th><th>3m · 1y</th><th>Trend · setup</th><th>Risk share</th><th>Advice</th></tr></thead><tbody>{a.holdings.map((h) => {
          const expanded = open === h.ticker, verdict = advised.get(h.ticker), order = orders.get(h.ticker), analysis = review.analyses[h.ticker];
          return <Fragment key={h.ticker}><tr className={expanded ? "focused-row" : ""} onClick={() => setOpen(expanded ? null : h.ticker)}>
            <td><span className="rank-cell">{expanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}<strong className="mono">{h.ticker}</strong></span><small>{h.name}{h.sector ? ` · ${h.sector}` : ""}</small></td>
            <td><WeightBar weight={h.weight} limit={h.limit} />{h.cluster !== null && <small className="cluster-tag" title={`Moves with ${a.clusters[h.cluster]?.members.filter((m) => m !== h.symbol).join(", ")}`}><Layers size={10} /> group {h.cluster + 1}</small>}</td>
            <td><strong>{money(h.value_base, base)}</strong><small>{units(h.quantity).replace("+", "")} × {level(h.price)} {h.currency}</small></td>
            <td>{h.pnl_pct !== null ? <><span className={tone(h.pnl_pct)}>{pct(h.pnl_pct)}</span><small>{signedMoney(h.pnl_base, base)}</small></> : <span className="muted">No cost</span>}</td>
            <td className="returns-cell"><span className={tone(h.returns["3M"])}>{pct(h.returns["3M"], 0)}</span> · <span className={tone(h.returns["1Y"])}>{pct(h.returns["1Y"], 0)}</span>{h.benchmark && <small>vs {h.benchmark} {pct(h.relative["1Y"], 0)} pts</small>}</td>
            <td>{h.structure ? <span className={`stance-chip stance-${STANCE_TONE[h.structure.stance] ?? "flat"}`}>{h.structure.label}</span> : "—"}<small>{h.above_200 === null ? "" : h.above_200 ? "Above 200-day" : "Below 200-day"}{h.below_invalidation ? " · below invalidation" : ""}</small></td>
            <td><strong>{plainPct(h.risk_share, 0)}</strong><small>β {h.beta?.toFixed(2) ?? "—"}</small></td>
            <td className="research-cell">{order ? <span className={`stance-chip stance-${ACTION_TONE[order.action]}`}>{order.action} → {order.target_weight.toFixed(1)}%</span> : verdict?.action ? <span className={`stance-chip stance-${ACTION_TONE[verdict.action]}`}>{verdict.action}</span> : <span className="muted">{ACTIVE.has(review.advice_status ?? "") ? "Reviewing…" : "—"}</span>}{order?.trade_units ? <small>{units(order.trade_units)} units</small> : null}{analysis && <small><span className={`rating ${ratingTone(analysis.rating)}`}>{analysis.rating}</span> {formatDate(analysis.trade_date)}</small>}</td>
          </tr>{expanded && <tr className="screen-detail"><td colSpan={8}><HoldingDetail h={h} base={base} verdict={verdict} order={order} analysis={analysis} onAnalyze={onAnalyze} onOpenRun={onOpenRun} /></td></tr>}</Fragment>;
        })}</tbody></table></div>
        {a.notes.map((note) => <p className="outcome-note" key={note}><Info size={12} /> {note}</p>)}
      </section>
    </>}
  </>;
}

function Progress({ stage, done, total, copy }: { stage?: string; done?: number; total?: number; copy: string }) {
  return <section className="screen-progress"><RefreshCw className="spin" size={16} /><div><strong>{stage ?? "Starting"}…</strong>{!!total && <div className="mini-progress"><span style={{ width: `${Math.min(100, ((done ?? 0) / total) * 100)}%` }} /></div>}<small>{copy}</small></div></section>;
}

function WeightBar({ weight, limit }: { weight: number; limit: number }) {
  const scale = Math.max(limit * 1.6, weight * 1.05, 1);
  return <div className={`weight-bar ${weight > limit ? "over" : ""}`} title={`${weight.toFixed(1)}% of the book; limit ${limit.toFixed(0)}%`}><strong>{weight.toFixed(1)}%</strong><div><span style={{ width: `${Math.min(100, (weight / scale) * 100)}%` }} /><i style={{ left: `${(limit / scale) * 100}%` }} /></div></div>;
}

function HealthCard({ a }: { a: ReviewAnalytics }) {
  const grade = GRADE_TONE[a.health.grade];
  return <section className="table-card review-health"><div className="table-toolbar"><div><h2><Stethoscope size={16} /> Portfolio health</h2><span>Six checks a portfolio manager makes, against a {a.limits.label.toLowerCase()} profile and a {strategyName(a.strategy)?.label.toLowerCase() ?? "position"} horizon</span></div></div>
    <div className="health-grid">
      <div className={`health-score grade-${grade}`}><span className="eyebrow">HEALTH SCORE</span><strong>{a.health.grade}</strong><b>{a.health.score}<small>/100</small></b><p>{grade === "good" ? "Sound: fix the flags below and keep going." : grade === "fair" ? "Workable, with problems worth fixing soon." : "Structural problems: the plan should fix these first."}</p></div>
      <div className="component-bars health-components">{a.health.components.map((c) => <div key={c.key} title={c.detail}><span>{c.label}</span><div className="bar"><span className={c.score >= 70 ? "" : c.score >= 40 ? "fair" : "poor"} style={{ width: `${Math.max(3, c.score)}%` }} /></div><b>{c.score}</b><small>{c.detail}</small></div>)}</div>
      <div className="health-flags"><span className="eyebrow">WHAT COSTS IT POINTS</span>{a.health.flags.length ? <ul>{a.health.flags.map((f) => <li key={f.text} className={`flag-${f.severity}`}><ShieldAlert size={13} /><span>{f.text}</span></li>)}</ul> : <p className="muted">Nothing: every check passed.</p>}
        {a.regime.length > 0 && <div className="regime-lines"><span className="eyebrow">THE MARKETS YOU ARE IN</span>{a.regime.map((r) => <div key={r.benchmark}><span className={`regime-chip regime-${r.state === "uptrend" ? "on" : r.state === "downtrend" ? "off" : "mixed"}`}>{r.label}</span><small>{r.text}; {pct(r.ret_3m)} over 3 months</small></div>)}{a.volatility_index?.level && <div><span className="regime-chip regime-mixed">VIX {a.volatility_index.level}</span><small>higher than {a.volatility_index.percentile}% of the last year's days</small></div>}</div>}
      </div>
    </div></section>;
}

function PerformanceChart({ a }: { a: ReviewAnalytics }) {
  const container = useRef<HTMLDivElement | null>(null);
  const chart = a.performance.chart;
  const keys = Object.keys(chart.series).filter((key) => chart.series[key] && SERIES[key]);
  const [hidden, setHidden] = useState<Set<string>>(new Set(["QQQ", "ACWI", "BTC-USD"]));
  useEffect(() => {
    if (!container.current || !chart.dates.length) return;
    const element = container.current;
    const api: IChartApi = createChart(element, {
      width: element.clientWidth, height: 300,
      layout: { background: { type: ColorType.Solid, color: "#faf9f4" }, textColor: "#61706b" },
      grid: { vertLines: { color: "#eef0ea" }, horzLines: { color: "#e6e9e2" } },
      rightPriceScale: { borderColor: "#d8ddd5" }, timeScale: { borderColor: "#d8ddd5", rightOffset: 2 },
      crosshair: { vertLine: { color: "#91a39c" }, horzLine: { color: "#91a39c" } },
    });
    keys.filter((key) => !hidden.has(key)).forEach((key) => {
      const spec = SERIES[key], values = chart.series[key]!;
      const line = api.addSeries(LineSeries, { color: spec.color, lineWidth: spec.width, title: spec.label, priceLineVisible: false, lastValueVisible: key === "portfolio" || key === "blended", lineStyle: spec.dashed ? LineStyle.Dashed : LineStyle.Solid });
      line.setData(chart.dates.map((time, index) => values[index] === null ? { time: time as Time } : { time: time as Time, value: values[index] as number }));
    });
    api.timeScale().fitContent();
    const resize = new ResizeObserver(() => api.applyOptions({ width: element.clientWidth }));
    resize.observe(element);
    return () => { resize.disconnect(); api.remove(); };
  }, [a, hidden]);
  const toggle = (key: string) => setHidden((current) => { const next = new Set(current); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  return <div className="review-chart"><div className="chart-legend">{keys.map((key) => <button key={key} className={hidden.has(key) ? "off" : ""} onClick={() => toggle(key)}><i style={{ background: SERIES[key].color }} />{SERIES[key].label}</button>)}</div><div ref={container} className="review-chart-canvas" /><small className="muted">A year rebased to 100, in {a.currency}. Your line is today's holdings held through the year; the blend holds each market's index in your book's proportions.</small></div>;
}

function PerformanceCard({ a }: { a: ReviewAnalytics }) {
  const perf = a.performance, r = a.risk, benches = perf.benchmarks.filter((b) => b.symbol !== "BTC-USD" || a.holdings.some((h) => h.kind === "crypto"));
  const blend = perf.blend.map((b) => `${b.weight.toFixed(0)}% ${SERIES[b.benchmark]?.label ?? b.benchmark}`).join(" · ");
  const stats: [string, string, string?][] = [
    ["Volatility, a year", plainPct(r.volatility, 0), `blend ${plainPct(r.benchmark_volatility, 0)}`], ["Worst fall, a year", pct(r.drawdown, 0), `blend ${pct(r.benchmark_drawdown, 0)}`],
    ["Beta", r.beta?.toFixed(2) ?? "—", `to the blend · ${r.beta_spy?.toFixed(2) ?? "—"} to the S&P 500`], ["Return per unit of risk", r.return_per_risk?.toFixed(2) ?? "—", "1-year return ÷ volatility"],
    ["Tracking error", plainPct(r.tracking_error, 0), `information ratio ${r.information_ratio?.toFixed(2) ?? "—"}`], ["Down / up capture", `${r.down_capture ?? "—"}% / ${r.up_capture ?? "—"}%`, "of the blend's down and up days"],
    ["1 day in 20 loses more than", money(r.var_95_day, a.currency), plainPct(r.var_95_day_pct, 2)], ["Diversification ratio", r.diversification_ratio?.toFixed(2) ?? "—", "1.0 = no diversification"],
  ];
  return <section className="table-card review-performance"><div className="table-toolbar"><div><h2><Radar size={16} /> Performance against the benchmarks</h2><span>All in {a.currency}, currency moves included · blend: {blend || "—"}</span></div></div>
    <div className="run-table-wrap"><table className="run-table perf-table"><thead><tr><th></th>{perf.windows.map((w) => <th key={w.key}>{w.key}</th>)}</tr></thead><tbody>
      <tr className="perf-own"><td><strong>Your holdings</strong></td>{perf.windows.map((w) => <td key={w.key} className={tone(w.portfolio)}>{pct(w.portfolio)}</td>)}</tr>
      <tr><td><strong>Blended benchmark</strong><small>your markets, your weights</small></td>{perf.windows.map((w) => <td key={w.key} className={tone(w.blended)}>{pct(w.blended)}</td>)}</tr>
      <tr className="perf-excess"><td><strong>Ahead of the blend</strong></td>{perf.windows.map((w) => { const gap = w.portfolio !== null && w.blended !== null ? w.portfolio - w.blended : null; return <td key={w.key}><strong className={tone(gap)}>{gap === null ? "—" : `${gap > 0 ? "+" : ""}${gap.toFixed(1)} pts`}</strong></td>; })}</tr>
      {benches.map((b) => <tr key={b.symbol}><td>{b.label}<small>{b.symbol}</small></td>{perf.windows.map((w) => <td key={w.key} className={tone(w.benchmarks[b.symbol])}>{pct(w.benchmarks[b.symbol])}</td>)}</tr>)}
    </tbody></table></div>
    <div className="perf-body"><PerformanceChart a={a} /><dl className="risk-stats">{stats.map(([label, value, detail]) => <div key={label}><dt>{label}</dt><dd>{value}</dd>{detail && <small>{detail}</small>}</div>)}</dl></div>
  </section>;
}

function Bars({ title, rows }: { title: string; rows: ReviewAnalytics["allocation"]["kind"] }) {
  return <div className="alloc-bars"><span className="eyebrow">{title}</span>{rows.slice(0, 7).map((row) => <div key={row.key}><span title={row.label}>{row.label}</span><div className="bar"><span style={{ width: `${Math.max(1, row.pct ?? 0)}%` }} /></div><b>{plainPct(row.pct, 0)}</b></div>)}</div>;
}

function AllocationCard({ a }: { a: ReviewAnalytics }) {
  const c = a.concentration;
  return <section className="table-card review-allocation"><div className="table-toolbar"><div><h2><Layers size={16} /> Where the money is</h2><span>Shares of the whole book, cash included</span></div></div>
    <div className="alloc-grid"><Bars title="ASSET CLASS" rows={a.allocation.kind} /><Bars title="MARKET" rows={a.allocation.market} /><Bars title="CURRENCY" rows={a.allocation.currency} /><Bars title="SECTOR" rows={a.allocation.sector} /></div>
    <div className="concentration-row"><dl><div><dt>Largest holding</dt><dd>{c.top_holding} · {plainPct(c.top_weight)}</dd></div><div><dt>Top five</dt><dd>{plainPct(c.top5_weight, 0)}</dd></div><div><dt>Behaves like</dt><dd>{c.effective_positions ?? "—"} equal positions</dd></div><div><dt>Average correlation</dt><dd>{a.correlation.average?.toFixed(2) ?? "—"}</dd></div></dl>
      <div className="cluster-list"><span className="eyebrow">HOLDINGS THAT MOVE TOGETHER</span>{a.clusters.length ? a.clusters.map((group, index) => <div key={index} className={group.weight > a.limits.max_cluster ? "over" : ""}><b>Group {index + 1} · {plainPct(group.weight, 0)}</b><span>{group.members.join(" · ")}</span><small>average correlation {group.correlation?.toFixed(2)}{group.weight > a.limits.max_cluster ? ` · above your ${a.limits.max_cluster}% for one bet` : ""}</small></div>) : <p className="muted">No two holdings move together closely (daily correlation under 0.7): the positions are separate bets.</p>}</div>
    </div></section>;
}

function HoldingDetail({ h, base, verdict, order, analysis, onAnalyze, onOpenRun }: { h: ReviewHolding; base: string; verdict?: PositionAdvice; order?: ReviewOrder; analysis?: ReviewDetail["analyses"][string]; onAnalyze: (ticker: string) => void; onOpenRun: (id: string) => void }) {
  const f = h.fundamentals, s = h.structure;
  const facts: [string, string][] = [
    ["Held", `${units(h.quantity).replace("+", "")} units${h.accounts.length ? ` · ${h.accounts.join(", ")}` : ""}`], ["Average price", h.average_price ? `${level(h.average_price)} ${h.cost_currency ?? h.currency}` : "—"],
    ["Last close", `${level(h.price)} ${h.currency} · ${formatDate(h.price_date)}`], ["Value", `${money(h.value, h.currency)}${h.currency !== base ? ` = ${money(h.value_base, base)}` : ""}`],
    ["1m / 3m / 6m / 1y", (["1M", "3M", "6M", "1Y"] as const).map((k) => pct(h.returns[k], 0)).join(" / ")], ["Against its market", h.benchmark ? `${pct(h.relative["3M"], 0)} / ${pct(h.relative["1Y"], 0)} pts (3m / 1y vs ${h.benchmark})` : "—"],
    ["Trend checks", h.checks_total ? `${h.checks_passed} of ${h.checks_total}` : "—"], ["From 52-week high", pct(h.pct_from_high, 0)],
    ["Volatility · worst fall", `${plainPct(h.volatility, 0)} · ${pct(h.drawdown, 0)}`], ["Risk share · beta", `${plainPct(h.risk_share, 0)} · ${h.beta?.toFixed(2) ?? "—"}`],
  ];
  if (h.kind === "stock") facts.push(["P/E · forward", `${f.pe?.toFixed(0) ?? "—"} · ${f.forward_pe?.toFixed(0) ?? "—"}`], ["ROE · op. margin", `${fraction(f.roe)} · ${fraction(f.operating_margin)}`], ["Analysts · target", `${f.analysts?.toFixed(0) ?? "—"} · ${pct(f.analyst_upside, 0)}`]);
  if (h.kind === "etf" || h.kind === "fund") facts.push(["Expense ratio · yield", `${plainPct(h.expense_ratio, 2)} · ${typeof h.dividend_yield === "number" ? plainPct(h.dividend_yield * 100, 1) : "—"}`]);
  facts.push(["Next earnings", h.next_earnings ? formatDate(h.next_earnings) : "—"]);
  return <div className="candidate-detail holding-detail">
    <div className="candidate-facts"><dl>{facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>{h.flags.length > 0 && <div className="flags-cell">{h.flags.map((flag) => <span key={flag}>{flag}</span>)}</div>}</div>
    <div className="candidate-setup">{s ? <><span className="eyebrow">WEEKLY SETUP · {s.trend.toUpperCase()} WEEKLY, {s.monthly_trend.toUpperCase()} MONTHLY</span><p>{s.new_money}</p><dl><div><dt>Buy zone</dt><dd>{zone(s.buy_zone)}</dd></div><div><dt>First target</dt><dd>{zone(s.target)}</dd></div><div><dt>Invalidation</dt><dd>{level(s.invalidation)}</dd></div><div><dt>Trigger</dt><dd>{level(s.trigger)}</dd></div></dl></> : <p className="muted">No weekly structure could be read for this holding.</p>}
      {analysis && <div className="pick-note"><span className="eyebrow">THE DESK'S LAST ANALYSIS</span><p><button className="link-button" onClick={() => onOpenRun(analysis.run_id)}><span className={`rating ${ratingTone(analysis.rating)}`}>{analysis.rating ?? "—"}</span> {formatDate(analysis.trade_date)}{analysis.action_now ? ` · ${analysis.action_now}` : ""} <ArrowRight size={11} /></button></p>{analysis.move && <p className="muted">{analysis.move}</p>}</div>}
      <div className="detail-actions"><button className="row-action" onClick={() => onAnalyze(h.ticker)}><FlaskConical size={12} /> Run a full analysis against my book</button></div>
    </div>
    <div className="advice-detail">{verdict?.action ? <><span className="eyebrow">POSITION REVIEW · CONVICTION {verdict.conviction}/5 · THESIS {verdict.thesis_status?.toUpperCase()}</span>
      <div className="advice-head"><span className={`stance-chip stance-${ACTION_TONE[verdict.action]}`}>{verdict.action}</span><span>{verdict.timing}</span><span>{h.weight.toFixed(1)}% → {(order?.target_weight ?? verdict.target_weight ?? h.weight).toFixed(1)}%</span>{order?.trade_units ? <b>{units(order.trade_units)} units · {signedMoney(order.trade_value, base)}</b> : null}</div>
      {order && order.action !== verdict.action && <p className="override"><Info size={12} /> The plan says <b>{order.action}</b>: {order.reason}</p>}
      <p>{verdict.assessment}</p><dl><div><dt>Plan</dt><dd>{verdict.plan}</dd></div><div><dt>Levels</dt><dd>Stop {level(verdict.stop)} · take profit {level(verdict.take_profit)} {h.currency}</dd></div><div><dt>Catalysts</dt><dd>{verdict.catalysts}</dd></div><div><dt>Risks</dt><dd>{verdict.risks}</dd></div></dl></>
      : verdict ? <div className="research-markdown"><Report markdown={verdict.markdown} /></div> : <p className="muted">Not reviewed by a model yet: ask for expert advice above.</p>}</div>
  </div>;
}

function AdvicePanel({ review, onAsked, onAnalyze, onSettings, onScreener }: { review: ReviewDetail; onAsked: () => void; onAnalyze: (ticker: string) => void; onSettings: () => void; onScreener: () => void }) {
  const [asking, setAsking] = useState(false), [config, setConfig] = useState<ProviderResponse | null>(null), [models, setModels] = useState<ModelFields>(EMPTY_MODEL), [savedModels, setSavedModels] = useState<Record<string, string[]>>({}), [quickCustom, setQuickCustom] = useState(""), [deepCustom, setDeepCustom] = useState(""), [language, setLanguage] = useState("English"), [tier, setTier] = useState<"deep" | "quick">("deep"), [error, setError] = useState(""), [sending, setSending] = useState(false), [raw, setRaw] = useState(false);
  useEffect(() => { if (!asking) return; loadModelDefaults().then((defaults) => { setConfig(defaults.config); setSavedModels(defaults.savedModels); if (defaults.fields) setModels(defaults.fields); setLanguage(defaults.prefs.output_language); }).catch((e) => setError(e.message)); }, [asking]);
  const advice = review.advice, status = review.advice_status, running = ACTIVE.has(status ?? ""), holdings = review.analytics?.holdings.length ?? 0;
  const send = async () => { setSending(true); setError(""); try { await api.adviseReview(review.id, adviceModel(models, quickCustom, deepCustom, language, tier)); setAsking(false); onAsked(); } catch (e) { setError(e instanceof Error ? e.message : "The advice could not be started"); } finally { setSending(false); } };
  return <section className="table-card research-card advice-card"><div className="table-toolbar"><div><h2><ListChecks size={16} /> The plan</h2><span>{advice ? `${advice.reviewed} holdings reviewed by ${advice.position_model ?? advice.model}${advice.position_model && advice.position_model !== advice.model ? `, the plan by ${advice.model}` : ""}${advice.provider ? ` · ${providerName(advice.provider)}` : ""}${advice.completed_at ? ` · ${formatTimestamp(advice.completed_at)}` : ""}${advice.usage ? ` · ${advice.usage.llm_calls} calls` : ""}` : "One review per holding and one plan for the book, from the evidence gathered for each"}</span></div>{!running && review.status === "completed" && <button className="secondary-button" onClick={() => setAsking(!asking)}>{asking ? <X size={14} /> : <Sparkles size={14} />} {asking ? "Cancel" : advice ? "Advise again" : "Get expert advice"}</button>}</div>
    {asking && <div className="research-form"><ModelSetup config={config} value={models} savedModels={savedModels} quickCustom={quickCustom} deepCustom={deepCustom} onQuickCustom={setQuickCustom} onDeepCustom={setDeepCustom} onChange={setModels} onSettings={onSettings} /><TierPicker value={tier} onChange={setTier} holdings={holdings} /><div className="depth-row"><p className="muted">The numbers above stay as they are; the advice reads them with today's news.</p><button className="primary-button" disabled={sending || !models.llm_provider} onClick={send}>{sending ? <RefreshCw className="spin" size={15} /> : <Stethoscope size={15} />} Start the review</button></div>{error && <div className="form-problem"><AlertCircle size={14} /> {error}</div>}</div>}
    {running && <Progress stage={review.progress?.stage} done={review.progress?.done} total={review.progress?.total} copy="News, analyst actions and profiles are read for each holding, each is reviewed on its own, then the plan is written over all of them." />}
    {status === "failed" && <div className="failure-banner"><AlertCircle size={16} /><div><strong>The advice failed; the numbers below are unaffected</strong><span>{review.advice_error}</span></div></div>}
    {advice && !running && (advice.plan && advice.sizing && !raw ? <PlanBody advice={advice} base={review.analytics?.currency ?? ""} onAnalyze={onAnalyze} onScreener={onScreener} onRaw={() => setRaw(true)} /> : <><div className="research-markdown"><Report markdown={advice.markdown} /></div>{advice.plan && <button className="link-button" onClick={() => setRaw(false)}>Back to the plan</button>}</>)}
    {!advice && !running && !asking && status !== "failed" && <p className="muted research-empty">Numbers only so far. They cannot see a guidance cut, a downgrade or an offering last week, and they do not weigh one holding against the others. Expert advice does both, and turns it into trades sized to your cash.</p>}
  </section>;
}

function PlanBody({ advice, base, onAnalyze, onScreener, onRaw }: { advice: ReviewAdvice; base: string; onAnalyze: (ticker: string) => void; onScreener: () => void; onRaw: () => void }) {
  const plan = advice.plan!, sizing = advice.sizing!;
  const trades = useMemo(() => sizing.orders.filter((o) => o.action !== "Hold"), [sizing]), holds = sizing.orders.filter((o) => o.action === "Hold");
  return <div className="plan-body">
    <div className="plan-summary"><span className="eyebrow">THE SHORT VERSION</span><p>{plan.summary}</p></div>
    <div className="run-table-wrap"><table className="run-table orders-table"><thead><tr><th>#</th><th>Order</th><th>Weight now → after</th><th>Trade</th><th>When</th><th>Why</th></tr></thead><tbody>{trades.map((o) => <tr key={o.ticker}>
      <td className="rank-cell">{o.priority}</td>
      <td><span className={`stance-chip stance-${ACTION_TONE[o.action]}`}>{o.action}</span> <strong className="mono">{o.ticker}</strong>{o.name && <small>{o.name}</small>}</td>
      <td className="mono">{o.current_weight.toFixed(1)}% → {o.target_weight.toFixed(1)}%</td>
      <td>{o.trade_units ? <><strong>{units(o.trade_units)} units</strong><small>{signedMoney(o.trade_value, base)}{o.price ? ` at about ${level(o.price)} ${o.currency}` : ""}</small></> : <><strong>{signedMoney(o.trade_value, base)}</strong><small>{o.held ? "" : "price it before ordering"}</small></>}</td>
      <td className="when-cell">{o.timing}</td><td className="why-cell">{o.reason}</td>
    </tr>)}{!trades.length && <tr><td colSpan={6} className="muted">No trades: the plan holds everything.</td></tr>}</tbody></table></div>
    <div className="plan-foot"><span><Wallet size={13} /> Cash after the plan: <b>{money(sizing.cash_after, base)}</b> ({plainPct(sizing.cash_after_pct)}) · turnover {money(sizing.turnover, base)}</span>{holds.length > 0 && <span>Hold: {holds.map((o) => o.ticker).join(", ")}</span>}</div>
    {sizing.warnings.length > 0 && <ul className="import-notes">{sizing.warnings.map((w) => <li key={w}><AlertCircle size={12} /> {w}</li>)}</ul>}
    <div className="plan-grid">{([["Health", plan.health], ["Performance", plan.performance], ["Risks", plan.risks], ["Cash", plan.cash_plan], ["What to watch", plan.watch]] as [string, string][]).map(([title, text]) => <article key={title}><span className="eyebrow">{title.toUpperCase()}</span><p>{text}</p></article>)}</div>
    {plan.opportunities.length > 0 && <><div className="plan-subhead"><Lightbulb size={15} /> <strong>Where to look for what the book lacks</strong></div><div className="pick-grid">{plan.opportunities.map((idea) => <article key={idea.idea} className="pick-card pick-buy"><header><strong>{idea.idea}</strong>{idea.ticker && <span className="mono">{idea.ticker}</span>}</header><p>{idea.why}</p><dl><div><dt>Size</dt><dd>{idea.size}</dd></div><div><dt>Next step</dt><dd>{idea.next_step}</dd></div></dl>{idea.ticker ? <button className="link-button" onClick={() => onAnalyze(idea.ticker!)}>Run the full analysis <ArrowRight size={12} /></button> : <button className="link-button" onClick={onScreener}>Open the Screener <ArrowRight size={12} /></button>}</article>)}</div></>}
    <button className="link-button" onClick={onRaw}>Read the full write-up, with every position review</button>
  </div>;
}
