import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CandlestickSeries,
  ColorType,
  createChart,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type CandlestickData,
  type IChartApi,
  type ISeriesApi,
  type SeriesType,
  type Time,
} from "lightweight-charts";
import { computeIndicators } from "../../data/liveIndicators";
import { live, type ChartRange, type LiveBar } from "../../data/live";
import type { PrecomputedIndicators, PricePoint } from "../../data/types";

interface IndicatorChartProps {
  ticker: string;
  data: PricePoint[];
  /** Server-precomputed indicators, index-aligned with `data`. Absent for non-detail tickers. */
  indicators?: PrecomputedIndicators | null;
  companyName?: string;
  /** Height of the price pane in px (indicator panes add to it). */
  height?: number;
}

type RangeKey = "1D" | "5D" | "1M" | "3M" | "6M" | "1Y" | "5Y" | "MAX";
type ToggleKey = "sma50" | "sma200" | "bb" | "rsi" | "macd";

// `api` is the sidecar range that supplies the bars. 1M..1Y share one 3y daily fetch so SMA200 has
// lookback; the visible window is then sliced client-side. 5Y is weekly and MAX is monthly (Yahoo intervals).
const RANGES: { key: RangeKey; days: number; api: ChartRange; intraday?: boolean }[] = [
  { key: "1D", days: 1, api: "1d", intraday: true },
  { key: "5D", days: 5, api: "5d", intraday: true },
  { key: "1M", days: 30, api: "3y" },
  { key: "3M", days: 91, api: "3y" },
  { key: "6M", days: 182, api: "3y" },
  { key: "1Y", days: 365, api: "3y" },
  { key: "5Y", days: 1826, api: "5y" },
  { key: "MAX", days: Infinity, api: "max" },
];

interface LiveSet {
  bars: PricePoint[];
  interval: string;
  intraday: boolean;
  asOf: string;
  source: string;
}

function _toPoints(bars: LiveBar[]): PricePoint[] {
  return bars.map((b) => ({
    time: b.time as string,
    open: b.open ?? b.close,
    high: b.high ?? b.close,
    low: b.low ?? b.close,
    close: b.close,
    volume: b.volume ?? undefined,
  }));
}

const _fmtTime = (t: string | number) =>
  typeof t === "number" ? new Date(t * 1000).toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : t;

const TOGGLES: { key: ToggleKey; label: string; color: string }[] = [
  { key: "sma50", label: "SMA50", color: "#3b82f6" },
  { key: "sma200", label: "SMA200", color: "#f59e0b" },
  { key: "bb", label: "BB", color: "#8b5cf6" },
  { key: "rsi", label: "RSI", color: "#a855f7" },
  { key: "macd", label: "MACD", color: "#14b8a6" },
];

const SUB_PANE_HEIGHT = 96;
const DAY_MS = 86_400_000;

interface Theme {
  bg: string;
  text: string;
  border: string;
  grid: string;
  up: string;
  down: string;
}

function _cssVar(name: string, fallback: string): string {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

function _readTheme(): Theme {
  return {
    bg: _cssVar("--bg-surface", "#ffffff"),
    text: _cssVar("--text-secondary", "#5c5c5c"),
    border: _cssVar("--border", "#d9d9d9"),
    grid: _cssVar("--chart-grid", "#e5e5e5"),
    up: _cssVar("--chart-up", "#00a651"),
    down: _cssVar("--chart-down", "#cc0000"),
  };
}

function _alpha(hex: string, a: number): string {
  const m = /^#([0-9a-f]{6})$/i.exec(hex);
  if (!m) return hex;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
}

function _toLine(values: (number | null)[], data: PricePoint[]): { time: Time; value: number }[] {
  const out: { time: Time; value: number }[] = [];
  for (let i = 0; i < values.length && i < data.length; i++) {
    const v = values[i];
    if (v !== null && Number.isFinite(v)) out.push({ time: data[i].time as Time, value: v });
  }
  return out;
}

function _spanDays(data: PricePoint[]): number {
  if (data.length < 2) return 0;
  return (Date.parse(data[data.length - 1].time) - Date.parse(data[0].time)) / DAY_MS;
}

function _staticDefaultRange(data: PricePoint[]): RangeKey {
  const span = _spanDays(data);
  const fits = RANGES.filter((r) => !r.intraday && r.days <= 182 && span >= r.days - 7);
  return fits.length ? fits[fits.length - 1].key : "MAX";
}

function _rangeStart(data: PricePoint[], days: number): string {
  const last = Date.parse(data[data.length - 1].time);
  return new Date(last - days * DAY_MS).toISOString().slice(0, 10);
}

const _money = (v: number) => v.toLocaleString("en-US", { style: "currency", currency: "USD" });
function _vol(v: number): string {
  if (v >= 1e9) return `${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(2)}M`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(2)}K`;
  return v.toFixed(0);
}

export default function IndicatorChart({
  ticker,
  data: staticData,
  indicators: staticIndicators,
  companyName,
  height = 330,
}: IndicatorChartProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const candleRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeRef = useRef<ISeriesApi<"Histogram"> | null>(null);
  const overlayRef = useRef<ISeriesApi<SeriesType>[]>([]);

  const [sets, setSets] = useState<Partial<Record<ChartRange, LiveSet>>>({});
  const [liveOk, setLiveOk] = useState(false);
  const [loading, setLoading] = useState<ChartRange | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [picked, setPicked] = useState<RangeKey | null>(null);
  const dailySet = sets["3y"];
  // Until the user picks a range: 6M once live 3y data is in, else the largest short range the static history covers.
  const range: RangeKey = picked ?? (dailySet ? "6M" : _staticDefaultRange(staticData));
  const rangeDef = RANGES.find((r) => r.key === range) ?? RANGES[4];
  const wanted = sets[rangeDef.api];

  // Bars shown: the live set for the chosen range when loaded, else the live daily set, else the static baseline.
  const shown = wanted ?? (rangeDef.intraday ? undefined : dailySet);
  const isLive = !!shown;
  const data: PricePoint[] = shown ? shown.bars : staticData;
  const intraday = !!shown?.intraday;
  const indicators = useMemo<PrecomputedIndicators | null>(
    () => (shown ? computeIndicators(shown.bars.map((b) => b.close)) : (staticIndicators ?? null)),
    [shown, staticIndicators],
  );

  const supported = useMemo(() => {
    const span = intraday ? Infinity : _spanDays(data);
    return RANGES.filter((r) => {
      if (r.intraday) return liveOk;
      if (r.key === "MAX") return true;
      if (r.key === "5Y") return liveOk;
      return isLive ? true : span >= r.days - 7;
    }).map((r) => r.key);
  }, [data, intraday, isLive, liveOk]);

  const fetchRange = useCallback(
    (api: ChartRange, signal?: AbortSignal) => {
      setLoading(api);
      live.chart(ticker, api, signal).then(
        (c) => {
          setSets((p) => ({
            ...p,
            [api]: { bars: _toPoints(c.bars), interval: c.interval, intraday: c.intraday, asOf: c.asOf, source: c.source },
          }));
          setLiveOk(true);
          setFailed(null);
          setLoading((l) => (l === api ? null : l));
        },
        (e: Error) => {
          if (signal?.aborted) return;
          setLoading((l) => (l === api ? null : l));
          setFailed(e.message);
        },
      );
    },
    [ticker],
  );

  // Live daily set on mount (also tells us whether the sidecar is up); static baseline stays until it lands.
  useEffect(() => {
    const ctrl = new AbortController();
    fetchRange("3y", ctrl.signal);
    return () => ctrl.abort();
  }, [fetchRange]);

  const pickRange = (key: RangeKey) => {
    setPicked(key);
    const def = RANGES.find((r) => r.key === key);
    if (def && !sets[def.api]) fetchRange(def.api);
  };
  const [on, setOn] = useState<Record<ToggleKey, boolean>>({
    sma50: false,
    sma200: false,
    bb: false,
    rsi: false,
    macd: false,
  });
  const [hover, setHover] = useState<number | null>(null);
  const [mounted, setMounted] = useState(false);

  const subPanes = (on.rsi ? 1 : 0) + (on.macd ? 1 : 0);
  const totalHeight = height + subPanes * SUB_PANE_HEIGHT;
  const hasIndicators = !!indicators;

  const indexByTime = useMemo(() => new Map<string | number, number>(data.map((d, i) => [d.time, i])), [data]);

  useEffect(() => setMounted(true), []);

  const applyData = useCallback(
    (theme: Theme) => {
      const candle = candleRef.current;
      const volume = volumeRef.current;
      if (!candle || !volume) return;
      candle.setData(
        data.map<CandlestickData<Time>>((d) => ({
          time: d.time as Time,
          open: d.open,
          high: d.high,
          low: d.low,
          close: d.close,
        })),
      );
      volume.setData(
        data.map((d, i) => ({
          time: d.time as Time,
          value: d.volume ?? 0,
          color: _alpha(d.close >= (i > 0 ? data[i - 1].close : d.open) ? theme.up : theme.down, 0.45),
        })),
      );
    },
    [data],
  );

  const applyRange = useCallback(() => {
    const chart = chartRef.current;
    if (!chart || data.length === 0) return;
    const def = RANGES.find((r) => r.key === range);
    try {
      if (!def || def.days === Infinity || intraday || def.api === "5y" || def.api === "max") {
        chart.timeScale().fitContent();
      } else {
        chart.timeScale().setVisibleRange({
          from: _rangeStart(data, def.days) as Time,
          to: data[data.length - 1].time as Time,
        });
      }
    } catch {
      chart.timeScale().fitContent();
    }
  }, [data, range, intraday]);

  // Create the chart once per dataset.
  useEffect(() => {
    if (!mounted || !containerRef.current || data.length === 0) return;
    const theme = _readTheme();
    const chart = createChart(containerRef.current, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: theme.bg },
        textColor: theme.text,
        fontSize: 11,
        attributionLogo: true,
      },
      grid: { vertLines: { color: theme.grid }, horzLines: { color: theme.grid } },
      rightPriceScale: { borderColor: theme.border },
      timeScale: { borderColor: theme.border, timeVisible: intraday },
      crosshair: { mode: 1 },
    });
    chartRef.current = chart;

    const candle = chart.addSeries(CandlestickSeries, {
      upColor: theme.up,
      downColor: theme.down,
      borderUpColor: theme.up,
      borderDownColor: theme.down,
      wickUpColor: theme.up,
      wickDownColor: theme.down,
    });
    candle.priceScale().applyOptions({ scaleMargins: { top: 0.06, bottom: 0.22 } });
    candleRef.current = candle;

    const volume = chart.addSeries(HistogramSeries, { priceFormat: { type: "volume" }, priceScaleId: "" });
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.84, bottom: 0 } });
    volumeRef.current = volume;

    applyData(theme);

    chart.subscribeCrosshairMove((p) => {
      const t = p.time as string | number | undefined;
      setHover(t !== undefined && p.seriesData.size > 0 ? (indexByTime.get(t) ?? null) : null);
    });

    const restyle = () => {
      const t = _readTheme();
      chart.applyOptions({
        layout: { background: { type: ColorType.Solid, color: t.bg }, textColor: t.text },
        grid: { vertLines: { color: t.grid }, horzLines: { color: t.grid } },
        rightPriceScale: { borderColor: t.border },
        timeScale: { borderColor: t.border },
      });
      candle.applyOptions({
        upColor: t.up,
        downColor: t.down,
        borderUpColor: t.up,
        borderDownColor: t.down,
        wickUpColor: t.up,
        wickDownColor: t.down,
      });
      applyData(t);
    };
    const mo = new MutationObserver(restyle);
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    mq.addEventListener("change", restyle);

    return () => {
      mo.disconnect();
      mq.removeEventListener("change", restyle);
      chart.remove();
      chartRef.current = null;
      candleRef.current = null;
      volumeRef.current = null;
      overlayRef.current = [];
    };
  }, [mounted, data, applyData, indexByTime, intraday]);

  // Rebuild indicator series whenever a toggle flips (keeps pane indices simple).
  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    for (const s of overlayRef.current) chart.removeSeries(s);
    overlayRef.current = [];
    if (!indicators) return;

    const add = (
      def: Parameters<IChartApi["addSeries"]>[0],
      opts: object,
      values: { time: Time; value: number; color?: string }[],
      pane = 0,
    ) => {
      const s = chart.addSeries(def, opts, pane);
      s.setData(values as never);
      overlayRef.current.push(s);
      return s;
    };
    const line = (color: string, extra: object = {}) => ({
      color,
      lineWidth: 1 as const,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      ...extra,
    });

    if (on.sma50) add(LineSeries, line("#3b82f6"), _toLine(indicators.sma50, data));
    if (on.sma200) add(LineSeries, line("#f59e0b"), _toLine(indicators.sma200, data));
    if (on.bb) {
      const band = line("#8b5cf6", { lineStyle: LineStyle.Dashed });
      add(LineSeries, band, _toLine(indicators.bbUpper, data));
      add(LineSeries, line("#8b5cf6", { lineStyle: LineStyle.Dotted }), _toLine(indicators.bbMiddle, data));
      add(LineSeries, band, _toLine(indicators.bbLower, data));
    }
    let pane = 1;
    if (on.rsi) {
      const s = add(LineSeries, line("#a855f7", { lastValueVisible: true }), _toLine(indicators.rsi, data), pane);
      for (const level of [30, 70]) {
        s.createPriceLine({
          price: level,
          color: "#a855f7",
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          axisLabelVisible: false,
          title: "",
        });
      }
      pane += 1;
    }
    if (on.macd) {
      const theme = _readTheme();
      const hist = indicators.macdHistogram
        .map((v, i) =>
          v !== null && Number.isFinite(v) && data[i]
            ? { time: data[i].time as Time, value: v, color: _alpha(v >= 0 ? theme.up : theme.down, 0.55) }
            : null,
        )
        .filter((d): d is { time: Time; value: number; color: string } => d !== null);
      add(HistogramSeries, { priceLineVisible: false, lastValueVisible: false }, hist, pane);
      add(LineSeries, line("#14b8a6"), _toLine(indicators.macdLine, data), pane);
      add(LineSeries, line("#f59e0b"), _toLine(indicators.macdSignal, data), pane);
    }
    const sizePanes = () => {
      const panes = chart.panes();
      for (let i = 1; i < panes.length; i++) panes[i].setHeight(SUB_PANE_HEIGHT);
    };
    sizePanes();
    applyRange();
    // The container grows after React re-renders; re-apply once layout has settled.
    const raf = requestAnimationFrame(sizePanes);
    return () => cancelAnimationFrame(raf);
  }, [on, indicators, data, mounted, applyRange]);

  useEffect(applyRange, [applyRange, mounted]);

  const attribution = (
    <>
      {" "}
      Charts by{" "}
      <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer" className="underline">
        TradingView Lightweight Charts
      </a>
      .
    </>
  );
  if (data.length === 0) {
    return (
      <div className="flex items-center justify-center text-sm text-text-secondary" style={{ height }}>
        Price history unavailable for {ticker}.
      </div>
    );
  }

  const last = data[data.length - 1];
  const idx = hover ?? data.length - 1;
  const bar = data[idx];
  const prev = idx > 0 ? data[idx - 1] : undefined;
  const chg = bar && prev ? bar.close - prev.close : null;
  const chgPct = chg !== null && prev ? (chg / prev.close) * 100 : null;
  const up = (chg ?? 0) >= 0;

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 mb-1.5">
        <div className="flex items-center gap-1" role="group" aria-label="Range">
          {RANGES.map((r) => {
            const ok = supported.includes(r.key);
            return (
              <button
                key={r.key}
                type="button"
                disabled={!ok}
                title={
                  ok ? undefined : r.intraday || r.key === "5Y" ? "Needs the live sidecar (npm run terminal)" : "Not enough history in the snapshot"
                }
                onClick={() => pickRange(r.key)}
                className={`px-2 py-0.5 text-[11px] font-medium rounded border tabular-nums ${
                  range === r.key
                    ? "bg-text-primary text-bg-base border-text-primary"
                    : "border-border text-text-secondary hover:text-text-primary"
                } disabled:opacity-35 disabled:cursor-not-allowed disabled:hover:text-text-secondary`}
              >
                {r.key}
              </button>
            );
          })}
        </div>
        <div className="flex items-center gap-1" role="group" aria-label="Indicators">
          {TOGGLES.map((t) => (
            <button
              key={t.key}
              type="button"
              aria-pressed={on[t.key]}
              disabled={!hasIndicators}
              title={hasIndicators ? undefined : "Indicators need price history"}
              onClick={() => setOn((p) => ({ ...p, [t.key]: !p[t.key] }))}
              className={`inline-flex items-center gap-1 px-2 py-0.5 text-[11px] font-medium rounded border ${
                on[t.key]
                  ? "border-text-primary text-text-primary bg-bg-elevated"
                  : "border-border text-text-secondary hover:text-text-primary"
              } disabled:opacity-35 disabled:cursor-not-allowed disabled:hover:text-text-secondary`}
            >
              <span
                className="inline-block w-2 h-2 rounded-full"
                style={{ background: t.color, opacity: on[t.key] ? 1 : 0.5 }}
              />
              {t.label}
            </button>
          ))}
        </div>
      </div>

      <div className="relative">
        {bar && (
          <div className="absolute left-2 top-1 z-10 pointer-events-none text-[11px] tabular-nums text-text-secondary bg-bg-surface/80 rounded px-1">
            <span className="text-text-primary font-medium">{ticker}</span> {_fmtTime(bar.time)} O{" "}
            <span className="text-text-primary">{_money(bar.open)}</span> H{" "}
            <span className="text-text-primary">{_money(bar.high)}</span> L{" "}
            <span className="text-text-primary">{_money(bar.low)}</span> C{" "}
            <span className="text-text-primary">{_money(bar.close)}</span>{" "}
            {chg !== null && chgPct !== null && (
              <span className={up ? "text-success" : "text-danger"}>
                {up ? "+" : "−"}
                {Math.abs(chg).toFixed(2)} ({up ? "+" : "−"}
                {Math.abs(chgPct).toFixed(2)}%)
              </span>
            )}{" "}
            Vol <span className="text-text-primary">{bar.volume ? _vol(bar.volume) : "—"}</span>
          </div>
        )}
        {!mounted ? (
          <div className="animate-pulse bg-bg-elevated rounded" style={{ height: totalHeight }} />
        ) : (
          <div
            ref={containerRef}
            style={{ height: totalHeight }}
            role="img"
            aria-label={`Candlestick chart for ${ticker}${companyName ? ` (${companyName})` : ""}`}
          />
        )}
      </div>

      <p className="mt-1 text-[10px] text-text-secondary">
        {shown ? (
          <>
            Live {shown.interval} bars, {shown.source} {"\u00b7"} as of{" "}
            {new Date(shown.asOf).toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" })}. SMA, Bollinger (20, 2), RSI (14)
            and MACD computed in the browser from these closes{shown.interval === "1d" ? "" : ` (per ${shown.interval} bar)`}.
          </>
        ) : (
          <>
            Snapshot: daily bars from the committed report, {_fmtTime(data[0].time)} to {_fmtTime(last.time)}.{" "}
            {hasIndicators ? "Indicators precomputed on the full history." : ""}
            {failed ? " Live chart unavailable (sidecar down?)." : loading ? " Loading live chart..." : ""}
          </>
        )}
        {shown && loading && " Loading..."}
        {rangeDef.intraday && !wanted && loading && " Loading intraday..."}
        {attribution}
      </p>
    </div>
  );
}
