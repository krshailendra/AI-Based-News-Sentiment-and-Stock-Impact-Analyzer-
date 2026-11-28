/** Reliability plot: mean predicted probability vs observed frequency per bin, with n. */
import { CartesianGrid, ComposedChart, Line, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis } from "recharts";

export interface ReliabilityBin {
  bin: string;
  n: number;
  mean_pred: number;
  observed: number;
}

export function CalibrationChart({ bins, height = 260 }: { bins: ReliabilityBin[]; height?: number }) {
  const diag = [
    { x: 0, y: 0 },
    { x: 1, y: 1 },
  ];
  const pts = bins.map((b) => ({ x: b.mean_pred, y: b.observed, n: b.n, bin: b.bin }));
  return (
    <div style={{ height }} role="img" aria-label="Reliability plot">
      <ResponsiveContainer>
        <ComposedChart margin={{ top: 8, right: 16, bottom: 18, left: 4 }}>
          <CartesianGrid stroke="#EEEEEE" />
          <XAxis
            type="number"
            dataKey="x"
            domain={[0, 1]}
            tick={{ fontSize: 11, fontFamily: "IBM Plex Mono" }}
            label={{ value: "Predicted probability", position: "insideBottom", offset: -10, fontSize: 11, fill: "#666666" }}
          />
          <YAxis
            type="number"
            dataKey="y"
            domain={[0, 1]}
            tick={{ fontSize: 11, fontFamily: "IBM Plex Mono" }}
            label={{ value: "Observed frequency", angle: -90, position: "insideLeft", fontSize: 11, fill: "#666666" }}
            width={56}
          />
          <Line data={diag} dataKey="y" stroke="#B3B3B3" strokeDasharray="4 4" dot={false} isAnimationActive={false} />
          <Scatter data={pts} fill="#2E9A45" isAnimationActive={false} />
          <Tooltip
            content={({ payload }) => {
              const p = payload?.[0]?.payload as { bin?: string; n?: number; x?: number; y?: number } | undefined;
              if (!p?.bin) return null;
              return (
                <div className="panel px-2 py-1 text-xs">
                  <div className="num">bin {p.bin}, n={p.n}</div>
                  <div className="num">pred {p.x?.toFixed(3)} · obs {p.y?.toFixed(3)}</div>
                </div>
              );
            }}
          />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}
