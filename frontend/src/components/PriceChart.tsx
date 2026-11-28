/** Adjusted daily candles with event markers: shape + letter = event group, colour = that day's sentiment. */
import {
  CandlestickSeries,
  ColorType,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  type IChartApi,
  type SeriesMarker,
  type Time,
} from "lightweight-charts";
import { useEffect, useMemo, useRef } from "react";
import type { Event, PriceBar } from "../api/schemas";
import { EVENT_GROUP, GROUP_LABEL, type MarkerGroup } from "../lib/enums";

const GROUP_MARK: Record<MarkerGroup, { shape: "circle" | "square"; text: string }> = {
  earnings: { shape: "square", text: "R" },
  corporate: { shape: "circle", text: "D" },
  governance: { shape: "circle", text: "M" },
  risk: { shape: "square", text: "!" },
  capital: { shape: "circle", text: "C" },
  other: { shape: "circle", text: "·" },
};
const COL = { up: "#1E8E3E", down: "#D0342C", neutral: "#8C8C8C" };

export function sentimentColour(score: number | undefined): string {
  if (score === undefined) return COL.neutral;
  return score > 0.15 ? COL.up : score < -0.15 ? COL.down : COL.neutral;
}

/** Snap an event day to the first trading bar on or after it. */
export function snapToBars(day: string, bars: string[]): string | null {
  let lo = 0;
  let hi = bars.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if ((bars[mid] ?? "") < day) lo = mid + 1;
    else hi = mid;
  }
  return bars[lo] ?? null;
}

export function PriceChart({
  bars,
  events,
  sentimentByDay,
  onPick,
}: {
  bars: PriceBar[];
  events: Event[];
  sentimentByDay: Map<string, number>;
  onPick?: (eventId: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);

  const candles = useMemo(
    () =>
      bars
        .filter((b) => b.open !== null && b.high !== null && b.low !== null && b.close !== null)
        .map((b) => ({ time: b.date.slice(0, 10) as Time, open: b.open!, high: b.high!, low: b.low!, close: b.close! })),
    [bars],
  );

  const markers = useMemo(() => {
    const times = candles.map((c) => c.time as string);
    const byDay = new Map<string, { evs: Event[]; group: MarkerGroup }>();
    for (const e of events) {
      const d = e.event_day ?? e.event_time.slice(0, 10);
      const t = snapToBars(d, times);
      if (!t) continue;
      const g = EVENT_GROUP[e.event_type] ?? "other";
      const cur = byDay.get(t);
      if (cur) cur.evs.push(e);
      else byDay.set(t, { evs: [e], group: g });
    }
    const out: (SeriesMarker<Time> & { _ids: number[] })[] = [];
    for (const [t, { evs, group }] of [...byDay.entries()].sort(([a], [b]) => (a < b ? -1 : 1))) {
      const m = GROUP_MARK[group];
      out.push({
        time: t as Time,
        position: "aboveBar",
        shape: m.shape,
        color: sentimentColour(sentimentByDay.get(t)),
        text: evs.length > 1 ? `${m.text}${evs.length}` : m.text,
        size: 1,
        _ids: evs.map((e) => e.id),
      });
    }
    return out;
  }, [candles, events, sentimentByDay]);

  useEffect(() => {
    if (!box.current) return;
    const chart = createChart(box.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "#FFFFFF" }, textColor: "#666666", fontFamily: "IBM Plex Mono, monospace", fontSize: 11 },
      grid: { vertLines: { color: "#F0F0F0" }, horzLines: { color: "#F0F0F0" } },
      rightPriceScale: { borderColor: "#DDDDDD" },
      timeScale: { borderColor: "#DDDDDD" },
      localization: { locale: "en-IN", priceFormatter: (p: number) => `₹${p.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` },
    });
    chartRef.current = chart;
    return () => {
      chart.remove();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    const series = chart.addSeries(CandlestickSeries, {
      upColor: "#1E8E3E",
      downColor: "#D0342C",
      borderVisible: false,
      wickUpColor: "#1E8E3E",
      wickDownColor: "#D0342C",
    });
    series.setData(candles);
    const vol = chart.addSeries(HistogramSeries, { priceScaleId: "vol", color: "#D6D6D6", priceFormat: { type: "volume" } });
    chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    vol.setData(
      bars.filter((b) => b.volume !== null).map((b) => ({ time: b.date.slice(0, 10) as Time, value: b.volume ?? 0 })),
    );
    const plugin = createSeriesMarkers(series, markers);
    chart.timeScale().fitContent();
    const handler = (p: { time?: Time }) => {
      if (!p.time || !onPick) return;
      const m = markers.find((x) => x.time === p.time);
      const first = m?._ids[0];
      if (first !== undefined) onPick(first);
    };
    chart.subscribeClick(handler);
    return () => {
      // On unmount React runs the chart-creating effect's cleanup first (chart.remove()); touching the
      // disposed chart here would throw and blank the whole app. Its series are gone with it anyway.
      if (chartRef.current !== chart) return;
      chart.unsubscribeClick(handler);
      plugin.detach();
      chart.removeSeries(vol);
      chart.removeSeries(series);
    };
  }, [candles, bars, markers, onPick]);

  return (
    <div>
      <div ref={box} className="h-[340px] w-full" role="img" aria-label="Adjusted daily price chart with event markers" />
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted">
        {(Object.keys(GROUP_MARK) as MarkerGroup[]).map((g) => (
          <li key={g}>
            <span className="num mr-1 text-ink">{GROUP_MARK[g].shape === "square" ? "■" : "●"}{GROUP_MARK[g].text}</span>
            {GROUP_LABEL[g]}
          </li>
        ))}
        <li>
          Colour: <span className="text-up">● positive</span> / <span className="text-down">● negative</span> / ● neutral or no sentiment
        </li>
      </ul>
    </div>
  );
}
