import { useEffect, useState } from "react";
import { AlertCircle, ChevronDown, Info, RefreshCw } from "lucide-react";
import { api, CallOutcome, HorizonScore, TrackRecordData } from "./api";
import { strategyName } from "./Signal";
import { formatDate, ratingTone } from "./shared";

const signed = (value: number | null | undefined, digits = 1) => typeof value === "number" ? `${value > 0 ? "+" : ""}${value.toFixed(digits)}%` : "—";
const tone = (value: number | null | undefined) => typeof value !== "number" || value === 0 ? "" : value > 0 ? "positive" : "negative";
const RATINGS = ["Buy", "Overweight", "Hold", "Underweight", "Sell"];

function outcomeCell(outcome: CallOutcome | undefined, direction: number) {
  if (!outcome) return <td className="muted">pending</td>;
  const measure = outcome.alpha ?? outcome.raw, hit = direction !== 0 && measure * direction > 0, miss = direction !== 0 && !hit;
  return <td><span className={tone(measure)}>{signed(measure)}</span>{direction !== 0 && <i className={`hit-dot ${hit ? "hit" : miss ? "miss" : ""}`} title={hit ? "The call's direction was right" : "The call's direction was wrong"} />}<small>{outcome.alpha !== null ? `raw ${signed(outcome.raw)}` : "raw"}</small></td>;
}

function HorizonTile({ score }: { score: HorizonScore }) {
  const rate = score.hit_rate, verdict = rate === null || score.scored < 8 ? "Too few calls to judge" : rate >= 55 ? "An edge so far" : rate >= 45 ? "No better than a coin" : "Worse than a coin";
  return <article className="horizon-score"><span>{score.sessions} sessions later</span><strong className={rate === null ? "" : rate >= 55 ? "positive" : rate < 45 ? "negative" : ""}>{rate === null ? "—" : `${rate}%`}</strong><small>{score.hits} of {score.scored} directional calls right · {verdict}</small>
    <dl><div><dt>Bullish calls ({score.bullish})</dt><dd className={tone(score.bullish_alpha)}>{signed(score.bullish_alpha)} vs index</dd></div><div><dt>Bearish calls ({score.bearish})</dt><dd className={tone(score.bearish_alpha === null ? null : -score.bearish_alpha)}>{signed(score.bearish_alpha)} vs index</dd></div><div><dt>High conviction ({score.high_conviction})</dt><dd>{score.high_conviction_hit_rate === null ? "—" : `${score.high_conviction_hit_rate}% right`}</dd></div><div><dt>Still in the window</dt><dd>{score.pending}</dd></div></dl></article>;
}

/** Every past call against what its price did next: the check on whether to trust the next one. */
export function TrackRecord({ onOpen }: { onOpen: (id: string) => void }) {
  const [data, setData] = useState<TrackRecordData | null>(null), [error, setError] = useState(""), [loading, setLoading] = useState(true), [backtests, setBacktests] = useState(false), [all, setAll] = useState(false);
  useEffect(() => { setLoading(true); api.trackRecord(backtests).then((value) => { setData(value); setError(""); }).catch((e) => setError(e.message)).finally(() => setLoading(false)); }, [backtests]);
  const total = data ? Object.values(data.ratings).reduce((sum, value) => sum + value, 0) : 0;
  const calls = data ? (all ? data.calls : data.calls.slice(0, 8)) : [];
  return <section className="table-card track-record"><div className="table-toolbar"><div><h2>Track record</h2><span>{data ? `${total} rated calls against what the price did next${data.as_of ? `, prices to ${formatDate(data.as_of)}` : ""}. A call is right when it beat (bullish) or lagged (bearish) its index.` : "Every past call against what the price did next"}</span></div><div className="filter-actions"><button className={backtests ? "filter active" : "filter"} onClick={() => setBacktests(!backtests)}>Include backtest cells</button></div></div>
    {loading && !data ? <div className="chart-state"><RefreshCw className="spin" /> Scoring past calls against prices…</div> : error ? <div className="chart-state chart-error"><AlertCircle size={16} /> {error}</div> : data && total > 0 && <>
      <div className="horizon-scores">{data.horizons.map((score) => <HorizonTile key={score.sessions} score={score} />)}</div>
      <div className="rating-mix"><span>Rating mix</span><div>{RATINGS.map((rating) => data.ratings[rating] ? <i key={rating} className={`mix-${ratingTone(rating)} mix-${rating.toLowerCase()}`} style={{ flexGrow: data.ratings[rating] }} title={`${rating}: ${data.ratings[rating]}`}>{rating} {data.ratings[rating]}</i> : null)}</div></div>
      <ul className="record-notes">
        {data.bearish > 0 && data.bearish_on_unheld / data.bearish >= 0.3 && <li><Info size={12} /> {data.bearish_on_unheld} of {data.bearish} bearish calls were on names you did not hold. Without shorting they only mean "don't buy": runs launched with a strategy now say so, and "Your move" reads each call against your book.</li>}
        {data.ratings.Buy === 0 && total >= 10 && <li><Info size={12} /> The desk has never given its top rating (Buy, the gauge's Strong buy): its bullish calls stop at Overweight.</li>}
        {data.disagreeing_repeats.map((item) => <li key={`${item.ticker}${item.trade_date}`}><Info size={12} /> {item.ticker} on {formatDate(item.trade_date)} was decided more than once and came out {item.ratings.join(" and ")}: the same evidence, different answers. Treat a narrow call as a coin toss.</li>)}
        {data.horizons.filter((score) => score.high_conviction >= 5 && (score.high_conviction_hit_rate ?? 100) < 50).slice(0, 1).map((score) => <li key="conviction"><Info size={12} /> High conviction means the agents agree with each other, not that they are right: at {score.sessions} sessions those calls were right {score.high_conviction_hit_rate}% of the time.</li>)}
        {data.missing_prices.length > 0 && <li><AlertCircle size={12} /> No prices for {data.missing_prices.join(", ")}; their calls are not scored.</li>}
        <li><Info size={12} /> Few calls, one market phase: read these as a check on the desk, not a forecast. A backtest replays past dates point-in-time for a larger sample.</li>
      </ul>
      <div className="run-table-wrap"><table className="run-table record-table"><thead><tr><th>Call</th><th>Rating</th><th>Signal · move</th><th>5 sessions</th><th>20 sessions</th><th>60 sessions</th><th>Since</th></tr></thead><tbody>{calls.map((call) => <tr key={call.run_id}>
        <td><button className="ticker-link" onClick={() => onOpen(call.run_id)}>{call.ticker}</button><small>{formatDate(call.trade_date)}{call.backtest ? " · backtest" : ""}{strategyName(call.strategy) ? ` · ${strategyName(call.strategy)!.label}` : ""}</small></td>
        <td><span className={`rating ${ratingTone(call.rating)}`}>{call.rating}</span><small>{call.held === null ? "no book" : call.held > 0 ? `held ${call.held.toLocaleString(undefined, { maximumFractionDigits: 2 })}` : "not held"}</small></td>
        <td>{call.signal !== null ? <strong className="mono">{call.signal > 0 ? "+" : ""}{call.signal}</strong> : "—"}<small>{call.move ?? ""}</small></td>
        {outcomeCell(call.outcomes["5"], call.direction)}{outcomeCell(call.outcomes["20"], call.direction)}{outcomeCell(call.outcomes["60"], call.direction)}
        <td>{call.since ? <><span className={tone(call.since.raw)}>{signed(call.since.raw)}</span><small>{call.since.alpha !== null ? `${signed(call.since.alpha)} vs ${call.benchmark}` : "raw"}</small></> : "—"}</td>
      </tr>)}</tbody></table></div>
      {data.calls.length > 8 && <button className="link-button show-more" onClick={() => setAll(!all)}>{all ? "Show the latest 8" : `Show all ${data.calls.length} calls`} <ChevronDown size={12} className={all ? "rotated" : ""} /></button>}
    </>}
    {data && total === 0 && !loading && <p className="muted research-empty">No completed analysis has a rating yet.</p>}
  </section>;
}
