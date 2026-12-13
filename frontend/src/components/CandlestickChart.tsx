import React, { useMemo, useState } from "react";
import { Candle } from "../types";

interface Props {
  candles: Candle[];
  symbol: string;
  interval: string;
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

export const CandlestickChart: React.FC<Props> = ({ candles, symbol, interval, onIntervalChange }) => {
  const [hoverIdx, setHoverIdx] = useState<number | null>(null);
  const [showEma, setShowEma] = useState(true);

  const slice = useMemo(() => candles.slice(-50), [candles]);
  const fullEma9 = useMemo(() => calcEmaSeries(candles.map((c) => c.close), 9), [candles]);
  const fullEma21 = useMemo(() => calcEmaSeries(candles.map((c) => c.close), 21), [candles]);
  const ema9 = useMemo(() => fullEma9.slice(-slice.length), [fullEma9, slice.length]);
  const ema21 = useMemo(() => fullEma21.slice(-slice.length), [fullEma21, slice.length]);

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

  const stepX = (w - padX * 2) / Math.max(1, slice.length);
  const barW = Math.max(3, Math.min(10, stepX * 0.65));

  const yForPrice = (p: number) => 12 + ((maxP - p) / rangeP) * (priceH - 20);

  const emaPoints = (series: number[]) =>
    series
      .map((val, i) => `${(padX + i * stepX + stepX / 2).toFixed(1)},${yForPrice(val).toFixed(1)}`)
      .join(" ");

  const activeCandle = hoverIdx !== null && slice[hoverIdx] ? slice[hoverIdx] : slice[slice.length - 1];
  const firstClose = slice[0].close;
  const lastClose = slice[slice.length - 1].close;
  const pct = firstClose > 0 ? ((lastClose - firstClose) / firstClose) * 100 : 0;

  return (
    <div>
      <div className="row" style={{ marginBottom: 8, flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ fontWeight: 700, fontSize: 15 }}>{symbol}</span>
          <span className={`tabular ${pct >= 0 ? "text-green" : "text-red"}`} style={{ fontWeight: 700 }}>
            ₹{lastClose.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ({pct >= 0 ? "+" : ""}
            {pct.toFixed(2)}%)
          </span>
        </div>
        <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
          {onIntervalChange &&
            ["5m", "15m", "1d"].map((iv) => (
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
          height: 220,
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
            <polyline fill="none" stroke="#3b82f6" strokeWidth={1.4} points={emaPoints(ema9)} />
            <polyline fill="none" stroke="#f59e0b" strokeWidth={1.4} points={emaPoints(ema21)} />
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
    </div>
  );
};
