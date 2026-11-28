/** Mean CAR[-5, t] with its 95% bootstrap band. n shown in the legend. */
import { Area, CartesianGrid, ComposedChart, Legend, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { CurvePoint } from "../api/schemas";
import { fmtPct } from "../lib/format";

export interface CurveSeries {
  name: string;
  points: CurvePoint[];
  colour: string;
}

export function CarChart({ series, height = 300 }: { series: CurveSeries[]; height?: number }) {
  const days = [...new Set(series.flatMap((s) => s.points.map((p) => p.day)))].sort((a, b) => a - b);
  const rows = days.map((day) => {
    const r: Record<string, number | [number, number] | null> = { day };
    series.forEach((s, i) => {
      const p = s.points.find((x) => x.day === day);
      r[`m${i}`] = p?.car !== null && p?.car !== undefined ? p.car * 100 : null;
      r[`b${i}`] = p && p.ci_lo !== null && p.ci_hi !== null ? [p.ci_lo * 100, p.ci_hi * 100] : null;
    });
    return r;
  });
  const label = (s: CurveSeries) => `${s.name} (n=${(s.points[0]?.n ?? 0).toLocaleString("en-IN")})`;
  return (
    <div style={{ height }} role="img" aria-label="Cumulative abnormal return curve with 95% confidence band">
      <ResponsiveContainer>
        <ComposedChart data={rows} margin={{ top: 8, right: 16, bottom: 18, left: 4 }}>
          <CartesianGrid stroke="#EEEEEE" vertical={false} />
          <XAxis
            dataKey="day"
            type="number"
            domain={["dataMin", "dataMax"]}
            ticks={[-5, 0, 1, 5, 10, 15, 20]}
            tick={{ fontSize: 11, fontFamily: "IBM Plex Mono" }}
            label={{ value: "Trading days from event", position: "insideBottom", offset: -10, fontSize: 11, fill: "#666666" }}
          />
          <YAxis
            tick={{ fontSize: 11, fontFamily: "IBM Plex Mono" }}
            tickFormatter={(v: number) => `${v > 0 ? "+" : ""}${v.toFixed(1)}`}
            label={{ value: "Abnormal return, %", angle: -90, position: "insideLeft", fontSize: 11, fill: "#666666" }}
            width={56}
          />
          <ReferenceLine y={0} stroke="#B3B3B3" />
          <ReferenceLine x={0} stroke="#B3B3B3" strokeDasharray="3 3" />
          <Tooltip
            formatter={(v, name) => {
              if (Array.isArray(v)) return [`[${fmtPct(Number(v[0]) / 100)}, ${fmtPct(Number(v[1]) / 100)}]`, `${name} 95% CI`];
              return [fmtPct(Number(v) / 100), name];
            }}
            labelFormatter={(d) => `Day ${d}`}
            contentStyle={{ fontSize: 12, borderRadius: 4, borderColor: "#DDDDDD" }}
          />
          <Legend verticalAlign="top" height={24} wrapperStyle={{ fontSize: 12 }} />
          {series.map((s, i) => (
            <Area key={`b${s.name}`} dataKey={`b${i}`} stroke="none" fill={s.colour} fillOpacity={0.12} legendType="none" name={s.name} isAnimationActive={false} connectNulls />
          ))}
          {series.map((s, i) => (
            <Line key={`m${s.name}`} dataKey={`m${i}`} stroke={s.colour} strokeWidth={2} dot={false} name={label(s)} isAnimationActive={false} connectNulls />
          ))}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

export const SERIES_COLOURS = ["#2E9A45", "#B26A00", "#666666", "#F29926"];
