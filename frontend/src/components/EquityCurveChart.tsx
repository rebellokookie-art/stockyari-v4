import React from "react";

interface EquityPoint {
  ts: string;
  equity: number;
  pnl: number;
}

export const EquityCurveChart: React.FC<{ points: EquityPoint[] }> = ({ points }) => {
  if (!points || points.length < 2) {
    return <div className="kpi-label">Close at least 1 paper trade to render your equity curve.</div>;
  }

  const w = 600;
  const h = 140;
  const vals = points.map((p) => p.equity);
  const min = Math.min(...vals);
  const max = Math.max(...vals);
  const range = max - min || 1;

  const coords = points.map((p, i) => {
    const x = 10 + (i / Math.max(1, points.length - 1)) * (w - 20);
    const y = h - 14 - ((p.equity - min) / range) * (h - 28);
    return { x, y, p };
  });

  const polyline = coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(" ");
  const isPositive = vals[vals.length - 1] >= vals[0];
  const stroke = isPositive ? "var(--green)" : "var(--red)";

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      style={{
        width: "100%",
        height: 145,
        background: "var(--chart-bg)",
        borderRadius: 10,
        border: "1px solid var(--border)",
      }}
    >
      <polyline fill="none" stroke={stroke} strokeWidth={2.2} points={polyline} />
      {coords.map((c, idx) => (
        <circle key={idx} cx={c.x} cy={c.y} r={2.5} fill={stroke} />
      ))}
    </svg>
  );
};
