import React, { useMemo, useState } from "react";
import { Candle } from "../types";

interface Props {
  candles: Candle[];
  symbol: string;
  interval: string;
  indicators?: Record<string, number>;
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

function calcRsi(closes: number[], period = 14): number | null {
  if (closes.length < period + 1) return null;
  let gains = 0;
  let losses = 0;
  for (let i = closes.length - period; i < closes.length; i++) {
    const diff = closes[i] - closes[i - 1];
    if (diff >= 0) gains += diff;
    else losses -= diff;
  }
  if (losses === 0) return 100;
  const rs = gains / losses;
  return Math.round((100 - 100 / (1 + rs)) * 10) / 10;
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

export const CandlestickChart: React.FC<Props> = ({ candles, symbol, interval, indicators, onIntervalChange }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [showEma, setShowEma] = useState(true);
  const [showVwap, setShowVwap] = useState(true);
  const [showSR, setShowSR] = useState(true);

  const slice = useMemo(() => candles.slice(-50), [candles]);
  const closes = useMemo(() => candles.map((c) => c.close), [candles]);
  const fullEma9 = useMemo(() => calcEmaSeries(closes, 9), [closes]);
  const fullEma21 = useMemo(() => calcEmaSeries(closes, 21), [closes]);
  const fullEma12 = useMemo(() => calcEmaSeries(closes, 12), [closes]);
  const fullEma26 = useMemo(() => calcEmaSeries(closes, 26), [closes]);
  const ema9 = useMemo(() => fullEma9.slice(-slice.length), [fullEma9, slice.length]);
  const ema21 = useMemo(() => fullEma21.slice(-slice.length), [fullEma21, slice.length]);
  const vwapSeries = useMemo(() => calcVwapSeries(slice), [slice]);

  const rsiVal = indicators?.rsi_14 ?? calcRsi(closes);
  const atrVal = indicators?.atr_14 ?? calcAtr(candles);
  const macdVal =
    indicators?.macd ??
    (fullEma12.length && fullEma26.length
      ? Math.round((fullEma12[fullEma12.length - 1] - fullEma26[fullEma26.length - 1]) * 100) / 100
      : null);
  const vwapLatest = indicators?.vwap ?? (vwapSeries.length ? Math.round(vwapSeries[vwapSeries.length - 1] * 100) / 100 : null);

  if (!slice.length) {
    return <div className="kpi-label">No candle data available for {symbol}.</div>;
  }

  const w = 640;
  const priceH = 175;
  const volH = 42;
  const h = priceH + volH + 14;
  const padX = 8;

  const highs = slice.map((c) => c.high);
  const lows = slice.map((c) => c.low);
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
  const linePoints = (series: number[]) =>
    series
      .map((val, i) => `${(padX + i * stepX + stepX / 2).toFixed(1)},${yForPrice(val).toFixed(1)}`)
      .join(" ");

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
          <button
            className={`btn btn-sm ${showEma ? "btn-primary" : "btn-secondary"}`}
            onClick={() => setShowEma((v) => !v)}
          >
            EMA
          </button>
          <button
            className={`btn btn-sm ${showVwap ? "btn-primary" : "btn-secondary"}`}
            onClick={() => setShowVwap((v) => !v)}
          >
            VWAP
          </button>
          <button
            className={`btn btn-sm ${showSR ? "btn-primary" : "btn-secondary"}`}
            onClick={() => setShowSR((v) => !v)}
          >
            S/R
          </button>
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
          height: 225,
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
          const vy = h - vh - 4;

          return (
            <g key={i} onMouseEnter={() => setHoverIdx(i)} onClick={() => setHoverIdx(i)}>
              <rect x={cx - stepX / 2} y={0} width={stepX} height={h} fill="transparent" />
              <line x1={cx} y1={yH} x2={cx} y2={yL} stroke={color} strokeWidth={1.2} />
              <rect x={cx - barW / 2} y={bodyTop} width={barW} height={bodyH} fill={color} rx={1} />
              <rect x={cx - barW / 2} y={vy} width={barW} height={vh} fill={color} opacity={0.35} rx={1} />
            </g>
          );
        })}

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
        <span>RSI(14): {rsiVal != null ? rsiVal : "--"}</span>
        <span>MACD: {macdVal != null ? macdVal : "--"}</span>
        <span>ATR(14): {atrVal != null ? `₹${atrVal}` : "--"}</span>
      </div>
    </div>
  );
};
