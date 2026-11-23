import { ArrowDownRight, ArrowRight, ArrowUpRight, Target } from "lucide-react";
import type { RunSignal, SignalFactor, Strategy } from "./api";

// The five zones of every gauge, left to right; the server names the zone, these draw it.
export const ZONES = [
  { label: "Strong sell", color: "#c4554a" },
  { label: "Underweight", color: "#e59a8e" },
  { label: "Neutral", color: "#b8bfba" },
  { label: "Overweight", color: "#9fcd6b" },
  { label: "Strong buy", color: "#4f9a5d" },
] as const;

export const STRATEGIES: { id: Strategy; label: string; holding: string }[] = [
  { id: "swing", label: "Swing", holding: "2–8 weeks" },
  { id: "position", label: "Position", holding: "1–6 months" },
  { id: "long_term", label: "Long-term", holding: "1 year +" },
];
export const strategyName = (id: string | null | undefined) => STRATEGIES.find((item) => item.id === id);

const STRATEGY_KEY = "signaldesk.strategy";
/** The strategy and shorting choice last launched with, a per-browser convenience. */
export function rememberedStrategy(): { strategy: Strategy | null; allow_short: boolean } {
  try {
    const saved = JSON.parse(window.localStorage.getItem(STRATEGY_KEY) ?? "null");
    if (saved && (saved.strategy === null || STRATEGIES.some((item) => item.id === saved.strategy))) return { strategy: saved.strategy, allow_short: !!saved.allow_short };
  } catch { /* storage can be blocked; the default stands */ }
  return { strategy: "swing", allow_short: false };
}
export function rememberStrategy(value: { strategy: Strategy | null; allow_short: boolean }) {
  try { window.localStorage.setItem(STRATEGY_KEY, JSON.stringify(value)); } catch { /* not essential */ }
}

export const zoneTone = (zone: string | undefined) => zone === "Strong buy" || zone === "Overweight" ? "positive" : zone === "Strong sell" || zone === "Underweight" ? "negative" : "neutral";

function point(cx: number, cy: number, r: number, degrees: number) {
  const radians = (degrees * Math.PI) / 180;
  return [cx + r * Math.cos(radians), cy - r * Math.sin(radians)];
}

/** A half-dial from Strong sell (left) to Strong buy (right) with the needle at score (-100..100). */
export function Gauge({ score, size = 168, ticks = false, title }: { score: number; size?: number; ticks?: boolean; title?: string }) {
  const cx = 60, cy = 58, r = 46, width = 11, clamped = Math.max(-100, Math.min(100, score));
  const angle = 90 - clamped * 0.9, [nx, ny] = point(cx, cy, r - 9, angle);
  return <svg className="gauge" viewBox={ticks ? "-14 0 148 76" : "4 2 112 64"} width={size} role="img" aria-label={title ?? `Signal ${clamped} on a scale from −100, strong sell, to +100, strong buy`}>
    {ZONES.map((zone, index) => {
      const from = 180 - index * 36 - 1.2, to = 180 - (index + 1) * 36 + 1.2;
      const [x1, y1] = point(cx, cy, r, from), [x2, y2] = point(cx, cy, r, to);
      return <path key={zone.label} d={`M ${x1} ${y1} A ${r} ${r} 0 0 1 ${x2} ${y2}`} stroke={zone.color} strokeWidth={width} fill="none" />;
    })}
    {ticks && <g className="gauge-ticks">{[["Strong sell", 180, "end"], ["Underweight", 144, "end"], ["Neutral", 90, "middle"], ["Overweight", 36, "start"], ["Strong buy", 0, "start"]].map(([label, degrees, anchor]) => { const [x, y] = point(cx, cy, r + 11, Number(degrees)); return <text key={String(label)} x={x} y={Number(degrees) === 90 ? y - 1 : y + (Number(degrees) % 180 === 0 ? 4 : 0)} textAnchor={String(anchor) as "end" | "middle" | "start"}>{label}</text>; })}</g>}
    <line className="gauge-needle" x1={cx} y1={cy} x2={nx} y2={ny} strokeWidth={3} strokeLinecap="round" />
    <circle className="gauge-hub" cx={cx} cy={cy} r={4.5} />
  </svg>;
}

/** A compact gauge with its zone beside it, for tables. */
export function MiniGauge({ signal, title }: { signal: RunSignal; title?: string }) {
  const tip = title ?? `${signal.zone} (${signal.score > 0 ? "+" : ""}${signal.score}) · ${signal.conviction} conviction\n${signal.factors.map((f) => `${f.label}: ${f.reading}`).join("\n")}`;
  return <span className="mini-gauge" title={tip}><Gauge score={signal.score} size={44} title={tip} /><span className={`mini-zone ${zoneTone(signal.zone)}`}>{signal.zone}</span></span>;
}

function FactorBar({ factor }: { factor: SignalFactor }) {
  const width = Math.abs(factor.value) / 2;
  return <div className="factor-row"><span>{factor.label}</span><div className="factor-bar" aria-hidden="true"><i className={factor.value >= 0 ? "up" : "down"} style={factor.value >= 0 ? { left: "50%", width: `${width}%` } : { right: "50%", width: `${width}%` }} /></div><b className={factor.value > 0 ? "positive" : factor.value < 0 ? "negative" : ""}>{factor.reading}</b></div>;
}

/** The run's signal: the gauge, the views behind it, and the move it means for the caller's book. */
export function SignalPanel({ signal, horizon, usedBook }: { signal: RunSignal; horizon?: string | null; usedBook: boolean }) {
  const tone = zoneTone(signal.zone), strategy = strategyName(signal.strategy), move = signal.move;
  const MoveIcon = move?.tone === "positive" ? ArrowUpRight : move?.tone === "negative" ? ArrowDownRight : ArrowRight;
  return <section className="signal-panel">
    <div className="signal-dial"><span className="eyebrow">OVERALL SIGNAL</span><Gauge score={signal.score} size={230} ticks /><strong className={`signal-zone ${tone}`}>{signal.zone}</strong><small><span className="mono">{signal.score > 0 ? "+" : ""}{signal.score}</span> of ±100 · <b className={`conviction-chip conviction-${signal.conviction.toLowerCase()}`}>{signal.conviction} conviction</b></small><small>{signal.agree} of {signal.sided} views with a side agree</small></div>
    <div className="signal-factors"><span className="eyebrow">WHAT IT IS MADE OF</span>{signal.factors.map((factor) => <FactorBar key={factor.key} factor={factor} />)}<p className="muted">Each view is read from its agent's report and weighted: the final decision 40%, research 20%, sentiment and timing 15% each, the trader 10%.</p></div>
    {move && <div className={`signal-move move-${move.tone}`}><span className="eyebrow">YOUR MOVE{usedBook ? " · AGAINST YOUR BOOK" : ""}</span><strong><MoveIcon size={18} /> {move.headline}</strong><p>{move.detail}</p><dl>{strategy && <div><dt>Strategy</dt><dd>{strategy.label} · {strategy.holding}</dd></div>}{horizon && <div><dt>Plan horizon</dt><dd>{horizon}</dd></div>}</dl>{!usedBook && <small><Target size={11} /> Decide against your holdings to get a move sized to your position and cash.</small>}</div>}
  </section>;
}

/** How the run should judge its evidence: the holding period, and whether the caller sells short. */
export function StrategyPicker({ value, allowShort, onChange }: { value: Strategy | null; allowShort: boolean; onChange: (value: { strategy: Strategy | null; allow_short: boolean }) => void }) {
  return <div className="strategy-picker"><div className="horizon-tiles">{STRATEGIES.map((item) => <button key={item.id} type="button" className={value === item.id ? "selected" : ""} onClick={() => onChange({ strategy: item.id, allow_short: allowShort })}><strong>{item.label}</strong><span>Held {item.holding}</span></button>)}<button type="button" className={value === null ? "selected" : ""} onClick={() => onChange({ strategy: null, allow_short: allowShort })}><strong>Let the desk choose</strong><span>No horizon given</span></button></div>
    <label className="short-toggle"><input type="checkbox" checked={allowShort} onChange={(e) => onChange({ strategy: value, allow_short: e.target.checked })} /><span><strong>I can sell short</strong><small>Off: a bearish call on a name you don't hold reads "don't buy", never "reduce".</small></span></label></div>;
}
