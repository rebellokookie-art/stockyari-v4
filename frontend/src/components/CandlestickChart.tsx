import React, { useMemo, useState } from "react";
import { Candle, TradeRecord } from "../types";

interface Props {
  candles: Candle[];
  symbol: string;
  interval: string;
  indicators?: Record<string, number>;
  trades?: TradeRecord[];
  onIntervalChange?: (iv: string) => void;
}

function calcEmaSeries(closes: number[], period: number): number[] {
  if (!closes.length) return [];
  const k = 2 / (period + 1);
  const out: number[] = [closes[0]];
  for (let i = 1; i < closes.length; i++) {
    out.push(closes[i] * k + out[i - 1] * (1 - k));
  }
  return out;
}

function calcVwapSeries(candles: Candle[]): number[] {
  let cumPV = 0;
  let cumV = 0;
  return candles.map((c) => {
    const tp = (c.high + c.low + c.close) / 3;
    const v = Math.max(1, c.volume || 1);
    cumPV += tp * v;
    cumV += v;
    return cumPV / cumV;
  });
}

function calcBollingerSeries(closes: number[], period = 20, mult = 2): { upper: number[]; lower: number[]; mid: number[] } {
  const upper: number[] = [];
  const lower: number[] = [];
  const mid: number[] = [];
  for (let i = 0; i < closes.length; i++) {
    const start = Math.max(0, i - period + 1);
    const win = closes.slice(start, i + 1);
    const mean = win.reduce((a, b) => a + b, 0) / win.length;
    const variance = win.reduce((a, b) => a + (b - mean) ** 2, 0) / win.length;
    const std = Math.sqrt(variance);
    mid.push(mean);
    upper.push(mean + mult * std);
    lower.push(mean - mult * std);
  }
  return { upper, lower, mid };
}

function calcRsiSeries(closes: number[], period = 14): number[] {
  if (closes.length < 2) return closes.map(() => 50);
  const out: number[] = [];
  for (let i = 0; i < closes.length; i++) {
    if (i < period) {
      out.push(50);
      continue;
    }
    let gains = 0;
    let losses = 0;
    for (let j = i - period + 1; j <= i; j++) {
      const diff = closes[j] - closes[j - 1];
      if (diff >= 0) gains += diff;
      else losses -= diff;
    }
    if (losses === 0) out.push(100);
    else out.push(100 - 100 / (1 + gains / losses));
  }
  return out;
}

function calcRsi(closes: number[], period = 14): number | null {
  if (closes.length < period + 1) return null;
  const s = calcRsiSeries(closes, period);
  return Math.round(s[s.length - 1] * 10) / 10;
}

function calcAtr(candles: Candle[], period = 14): number | null {
  if (candles.length < period + 1) return null;
  let sum = 0;
  for (let i = candles.length - period; i < candles.length; i++) {
    const c = candles[i];
    const prevC = candles[i - 1].close;
    const tr = Math.max(c.high - c.low, Math.abs(c.high - prevC), Math.abs(c.low - prevC));
    sum += tr;
  }
  return Math.round((sum / period) * 100) / 100;
}

export const CandlestickChart: React.FC<Props> = ({ candles, symbol, interval, indicators, trades = [], onIntervalChange }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [showEma, setShowEma] = useState(true);
  const [showVwap, setShowVwap] = useState(true);
  const [showBB, setShowBB] = useState(false);
  const [showOsc, setShowOsc] = useState(false);
  const [showSR, setShowSR] = useState(true);

  const slice = useMemo(() => candles.slice(-50), [candles]);
  const closes = useMemo(() => candles.map((c) => c.close), [candles]);
  const fullEma9 = useMemo(() => calcEmaSeries(closes, 9), [closes]);
  const fullEma21 = useMemo(() => calcEmaSeries(closes, 21), [closes]);
  const fullEma12 = useMemo(() => calcEmaSeries(closes, 12), [closes]);
  const fullEma26 = useMemo(() => calcEmaSeries(closes, 26), [closes]);
  const fullBB = useMemo(() => calcBollingerSeries(closes, 20, 2), [closes]);
  const fullRsi = useMemo(() => calcRsiSeries(closes, 14), [closes]);
  const fullMacd = useMemo(() => fullEma12.map((v, i) => v - (fullEma26[i] ?? v)), [fullEma12, fullEma26]);
  const fullMacdSig = useMemo(() => calcEmaSeries(fullMacd, 9), [fullMacd]);

  const ema9 = useMemo(() => fullEma9.slice(-slice.length), [fullEma9, slice.length]);
  const ema21 = useMemo(() => fullEma21.slice(-slice.length), [fullEma21, slice.length]);
  const bbUpper = useMemo(() => fullBB.upper.slice(-slice.length), [fullBB.upper, slice.length]);
  const bbLower = useMemo(() => fullBB.lower.slice(-slice.length), [fullBB.lower, slice.length]);
  const rsiSlice = useMemo(() => fullRsi.slice(-slice.length), [fullRsi, slice.length]);
  const macdSlice = useMemo(() => fullMacd.slice(-slice.length), [fullMacd, slice.length]);
  const macdSigSlice = useMemo(() => fullMacdSig.slice(-slice.length), [fullMacdSig, slice.length]);
  const vwapSeries = useMemo(() => calcVwapSeries(slice), [slice]);

  const rsiVal = indicators?.rsi_14 ?? calcRsi(closes);
  const atrVal = indicators?.atr_14 ?? calcAtr(candles);
  const macdVal =
    indicators?.macd ??
    (fullMacd.length ? Math.round(fullMacd[fullMacd.length - 1] * 100) / 100 : null);
  const vwapLatest = indicators?.vwap ?? (vwapSeries.length ? Math.round(vwapSeries[vwapSeries.length - 1] * 100) / 100 : null);

  if (!slice.length) {
    return <div className="kpi-label">No candle data available for {symbol}.</div>;
  }

  const symbolTrades = trades.filter((t) => t.symbol.toUpperCase() === symbol.toUpperCase());
  const activeTrade = symbolTrades.find((t) => t.status === "OPEN") || symbolTrades[0];

  const w = 640;
  const priceH = 175;
  const volH = 40;
  const oscH = showOsc ? 56 : 0;
  const h = priceH + volH + oscH + 14;
  const padX = 8;

  const highs = slice.map((c) => c.high);
  const lows = slice.map((c) => c.low);
  if (showBB && bbUpper.length) {
    highs.push(...bbUpper);
    lows.push(...bbLower);
  }
  const maxP = Math.max(...highs);
  const minP = Math.min(...lows);
  const rangeP = maxP - minP || 1;
  const maxV = Math.max(...slice.map((c) => c.volume || 0), 1);

  const lookback = slice.slice(0, Math.max(1, slice.length - 5));
  const resistance = lookback.length ? Math.max(...lookback.map((c) => c.high)) : maxP;
  const support = lookback.length ? Math.min(...lookback.map((c) => c.low)) : minP;

  const breakouts: Array<{ idx: number; kind: "UP" | "DOWN" }> = [];
  for (let i = 10; i < slice.length; i++) {
    const win = slice.slice(i - 10, i);
    const prevHigh = Math.max(...win.map((c) => c.high));
    const prevLow = Math.min(...win.map((c) => c.low));
    if (slice[i].close > prevHigh && slice[i - 1].close <= prevHigh) {
      breakouts.push({ idx: i, kind: "UP" });
    } else if (slice[i].close < prevLow && slice[i - 1].close >= prevLow) {
      breakouts.push({ idx: i, kind: "DOWN" });
    }
  }

  const stepX = (w - padX * 2) / Math.max(1, slice.length);
  const barW = Math.max(3, Math.min(10, stepX * 0.65));
  const yForPrice = (p: number) => 12 + ((maxP - p) / rangeP) * (priceH - 20);
  const linePoints = (series: number[], yFn: (v: number) => number = yForPrice) =>
    series
      .map((val, i) => `${(padX + i * stepX + stepX / 2).toFixed(1)},${yFn(val).toFixed(1)}`)
      .join(" ");

  const oscTop = priceH + volH + 8;
  const yForRsi = (r: number) => oscTop + ((100 - Math.max(0, Math.min(100, r))) / 100) * (oscH - 8);
  const macdMaxAbs = Math.max(0.01, ...macdSlice.map((v) => Math.abs(v)), ...macdSigSlice.map((v) => Math.abs(v)));
  const yForMacd = (m: number) => oscTop + ((macdMaxAbs - m) / (2 * macdMaxAbs)) * (oscH - 8);

  const activeCandle = hoverIdx !== null && slice[hoverIdx] ? slice[hoverIdx] : slice[slice.length - 1];
  const firstClose = slice[0].close;
  const lastClose = slice[slice.length - 1].close;
  const pct = firstClose > 0 ? ((lastClose - firstClose) / firstClose) * 100 : 0;

  return (
    <div>
      <div className="row" style={{ marginBottom: 8, flexWrap: "wrap", gap: 6 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontWeight: 700, fontSize: 15 }}>{symbol}</span>
          <span className={`tabular ${pct >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
            ₹{lastClose.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ({pct >= 0 ? "+" : ""}
            {pct.toFixed(2)}%)
          </span>
        </div>
        <div style={{ display: "flex", gap: 4, alignItems: "center", flexWrap: "wrap" }}>
          {onIntervalChange &&
            ["1m", "5m", "15m", "1h", "1d"].map((iv) => (
              <button
                key={iv}
                className={`btn btn-sm ${interval === iv ? "btn-primary" : "btn-secondary"}`}
                onClick={() => onIntervalChange(iv)}
              >
                {iv}
              </button>
            ))}
          <button className={`btn btn-sm ${showEma ? "btn-primary" : "btn-secondary"}`} onClick={() => setShowEma((v) => !v)}>EMA</button>
          <button className={`btn btn-sm ${showVwap ? "btn-primary" : "btn-secondary"}`} onClick={() => setShowVwap((v) => !v)}>VWAP</button>
          <button className={`btn btn-sm ${showBB ? "btn-primary" : "btn-secondary"}`} onClick={() => setShowBB((v) => !v)}>BB</button>
          <button className={`btn btn-sm ${showOsc ? "btn-primary" : "btn-secondary"}`} onClick={() => setShowOsc((v) => !v)}>RSI/MACD</button>
          <button className={`btn btn-sm ${showSR ? "btn-primary" : "btn-secondary"}`} onClick={() => setShowSR((v) => !v)}>S/R</button>
        </div>
      </div>

      <div
        style={{
          fontSize: 11,
          color: "var(--muted)",
          marginBottom: 6,
          display: "flex",
          gap: 10,
          flexWrap: "wrap",
        }}
        className="tabular"
      >
        <span>O: ₹{activeCandle.open.toFixed(2)}</span>
        <span>H: ₹{activeCandle.high.toFixed(2)}</span>
        <span>L: ₹{activeCandle.low.toFixed(2)}</span>
        <span>C: ₹{activeCandle.close.toFixed(2)}</span>
        <span>Vol: {Number(activeCandle.volume || 0).toLocaleString("en-IN")}</span>
      </div>

      <svg
        viewBox={`0 0 ${w} ${h}`}
        style={{
          width: "100%",
          height: showOsc ? 280 : 225,
          background: "var(--chart-bg)",
          borderRadius: 10,
          border: "1px solid var(--border)",
          touchAction: "pan-y",
        }}
        onMouseLeave={() => setHoverIdx(null)}
      >
        {[0.25, 0.5, 0.75].map((frac) => {
          const y = 12 + frac * (priceH - 20);
          return <line key={frac} x1={0} y1={y} x2={w} y2={y} stroke="var(--border)" strokeDasharray="3 4" strokeWidth={0.8} />;
        })}

        {showSR && (
          <>
            <line x1={padX} y1={yForPrice(resistance)} x2={w - padX} y2={yForPrice(resistance)} stroke="var(--red)" strokeDasharray="4 3" strokeWidth={0.9} opacity={0.7} />
            <text x={w - padX - 4} y={Math.max(11, yForPrice(resistance) - 3)} textAnchor="end" fontSize="9" fill="var(--red)">
              R ₹{resistance.toFixed(1)}
            </text>
            <line x1={padX} y1={yForPrice(support)} x2={w - padX} y2={yForPrice(support)} stroke="var(--green)" strokeDasharray="4 3" strokeWidth={0.9} opacity={0.7} />
            <text x={w - padX - 4} y={Math.min(priceH - 2, yForPrice(support) + 9)} textAnchor="end" fontSize="9" fill="var(--green)">
              S ₹{support.toFixed(1)}
            </text>
          </>
        )}

        {activeTrade && activeTrade.entry_price >= minP * 0.85 && activeTrade.entry_price <= maxP * 1.15 && (
          <>
            <line x1={padX} y1={yForPrice(activeTrade.entry_price)} x2={w - padX} y2={yForPrice(activeTrade.entry_price)} stroke="var(--blue)" strokeWidth={1.1} strokeDasharray="5 2" />
            <text x={padX + 4} y={Math.max(11, yForPrice(activeTrade.entry_price) - 3)} fontSize="9" fill="var(--blue)">
              {activeTrade.side} ₹{activeTrade.entry_price.toFixed(1)}
            </text>
            {activeTrade.stop_loss > 0 && (
              <>
                <line x1={padX} y1={yForPrice(activeTrade.stop_loss)} x2={w - padX} y2={yForPrice(activeTrade.stop_loss)} stroke="var(--red)" strokeWidth={1} strokeDasharray="2 2" />
                <text x={padX + 4} y={Math.min(priceH - 2, yForPrice(activeTrade.stop_loss) + 9)} fontSize="9" fill="var(--red)">
                  SL ₹{activeTrade.stop_loss.toFixed(1)}
                </text>
              </>
            )}
            {activeTrade.target_price > 0 && (
              <>
                <line x1={padX} y1={yForPrice(activeTrade.target_price)} x2={w - padX} y2={yForPrice(activeTrade.target_price)} stroke="var(--green)" strokeWidth={1} strokeDasharray="2 2" />
                <text x={padX + 4} y={Math.max(11, yForPrice(activeTrade.target_price) - 3)} fontSize="9" fill="var(--green)">
                  TGT ₹{activeTrade.target_price.toFixed(1)}
                </text>
              </>
            )}
            {activeTrade.exit_price && activeTrade.exit_price > 0 && (
              <circle cx={w - padX - stepX / 2} cy={yForPrice(activeTrade.exit_price)} r={3.5} fill="var(--amber)" />
            )}
          </>
        )}

        {slice.map((c, i) => {
          const cx = padX + i * stepX + stepX / 2;
          const isUp = c.close >= c.open;
          const color = isUp ? "var(--green)" : "var(--red)";
          const yH = yForPrice(c.high);
          const yL = yForPrice(c.low);
          const yO = yForPrice(c.open);
          const yC = yForPrice(c.close);
          const bodyTop = Math.min(yO, yC);
          const bodyH = Math.max(1.5, Math.abs(yC - yO));

          const vh = Math.max(2, ((c.volume || 0) / maxV) * (volH - 6));
          const vy = priceH + volH - vh;

          return (
            <g key={i} onMouseEnter={() => setHoverIdx(i)} onClick={() => setHoverIdx(i)}>
              <rect x={cx - stepX / 2} y={0} width={stepX} height={h} fill="transparent" />
              <line x1={cx} y1={yH} x2={cx} y2={yL} stroke={color} strokeWidth={1.2} />
              <rect x={cx - barW / 2} y={bodyTop} width={barW} height={bodyH} fill={color} rx={1} />
              <rect x={cx - barW / 2} y={vy} width={barW} height={vh} fill={color} opacity={0.35} rx={1} />
            </g>
          );
        })}

        {showBB && slice.length >= 2 && (
          <>
            <polyline fill="none" stroke="rgba(148,163,184,0.65)" strokeWidth={1} strokeDasharray="3 3" points={linePoints(bbUpper)} />
            <polyline fill="none" stroke="rgba(148,163,184,0.65)" strokeWidth={1} strokeDasharray="3 3" points={linePoints(bbLower)} />
          </>
        )}

        {showEma && slice.length >= 2 && (
          <>
            <polyline fill="none" stroke="#3b82f6" strokeWidth={1.3} points={linePoints(ema9)} />
            <polyline fill="none" stroke="#f59e0b" strokeWidth={1.3} points={linePoints(ema21)} />
          </>
        )}

        {showVwap && slice.length >= 2 && (
          <polyline fill="none" stroke="#a855f7" strokeWidth={1.3} strokeDasharray="2 2" points={linePoints(vwapSeries)} />
        )}

        {showSR &&
          breakouts.slice(-3).map((b) => {
            const cx = padX + b.idx * stepX + stepX / 2;
            const cy = b.kind === "UP" ? Math.max(10, yForPrice(slice[b.idx].high) - 5) : Math.min(priceH - 4, yForPrice(slice[b.idx].low) + 10);
            return (
              <text key={b.idx} x={cx} y={cy} textAnchor="middle" fontSize="9" fontWeight="700" fill={b.kind === "UP" ? "var(--green)" : "var(--red)"}>
                {b.kind === "UP" ? "▲ BO" : "▼ BD"}
              </text>
            );
          })}

        {showOsc && slice.length >= 2 && (
          <>
            <line x1={0} y1={oscTop - 4} x2={w} y2={oscTop - 4} stroke="var(--border)" strokeWidth={1} />
            <line x1={padX} y1={yForRsi(70)} x2={w - padX} y2={yForRsi(70)} stroke="var(--red)" strokeDasharray="2 3" strokeWidth={0.7} opacity={0.5} />
            <line x1={padX} y1={yForRsi(30)} x2={w - padX} y2={yForRsi(30)} stroke="var(--green)" strokeDasharray="2 3" strokeWidth={0.7} opacity={0.5} />
            <polyline fill="none" stroke="#38bdf8" strokeWidth={1.3} points={linePoints(rsiSlice, yForRsi)} />
            <polyline fill="none" stroke="#10b981" strokeWidth={1.1} opacity={0.85} points={linePoints(macdSlice, yForMacd)} />
            <polyline fill="none" stroke="#f59e0b" strokeWidth={1} opacity={0.75} strokeDasharray="2 2" points={linePoints(macdSigSlice, yForMacd)} />
            <text x={padX + 4} y={oscTop + 8} fontSize="8" fill="#38bdf8">RSI(14)</text>
            <text x={padX + 48} y={oscTop + 8} fontSize="8" fill="#10b981">MACD</text>
          </>
        )}

        {hoverIdx !== null && slice[hoverIdx] && (
          <line
            x1={padX + hoverIdx * stepX + stepX / 2}
            y1={0}
            x2={padX + hoverIdx * stepX + stepX / 2}
            y2={h}
            stroke="var(--muted)"
            strokeDasharray="2 2"
            strokeWidth={1}
          />
        )}
      </svg>

      <div className="row tabular" style={{ marginTop: 6, fontSize: 11, color: "var(--muted)", flexWrap: "wrap", gap: 10 }}>
        <span style={{ color: "#3b82f6" }}>EMA9: ₹{ema9[ema9.length - 1]?.toFixed(1)}</span>
        <span style={{ color: "#f59e0b" }}>EMA21: ₹{ema21[ema21.length - 1]?.toFixed(1)}</span>
        <span style={{ color: "#a855f7" }}>VWAP: {vwapLatest != null ? `₹${vwapLatest}` : "--"}</span>
        {showBB && <span>BB(20,2): ₹{bbLower[bbLower.length - 1]?.toFixed(1)}–₹{bbUpper[bbUpper.length - 1]?.toFixed(1)}</span>}
        <span>RSI(14): {rsiVal != null ? rsiVal : "--"}</span>
        <span>MACD: {macdVal != null ? macdVal : "--"}</span>
        <span>ATR(14): {atrVal != null ? `₹${atrVal}` : "--"}</span>
      </div>
    </div>
  );
};
