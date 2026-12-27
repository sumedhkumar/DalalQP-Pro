import NumberFlow from "@number-flow/react";
import { AnimatePresence, motion } from "motion/react";
import { lazy, Suspense, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { DeskBar } from "../components/DeskBar";
import { ReplayBar } from "../components/ReplayBar";
import { SlipCard } from "../components/SlipCard";
import { pct, price, signed, tone } from "../lib/format";
import { useStore } from "../lib/store";
import type { Row, Trade } from "../lib/types";
import { layoutRiver, nearest, type Plate } from "../scenes/riverLayout";
import { RiverSvg } from "../scenes/RiverSvg";

const River = lazy(() => import("../scenes/River"));

const hasWebGL = (() => {
  try {
    return !!document.createElement("canvas").getContext("webgl2");
  } catch {
    return false;
  }
})();

export function useSize<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([e]) => setSize({ w: Math.floor(e.contentRect.width), h: Math.floor(e.contentRect.height) }));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, size] as const;
}

export function Spark({ values, up, w = 56, h = 20 }: { values: number[]; up: boolean; w?: number; h?: number }) {
  if (values.length < 2) return <svg width={w} height={h} aria-hidden />;
  const min = Math.min(...values), max = Math.max(...values);
  const points = values.map((v, i) => `${(i / (values.length - 1)) * w},${h - 1 - ((v - min) / (max - min || 1)) * (h - 2)}`).join(" ");
  return (
    <svg width={w} height={h} aria-hidden className="flex-none">
      <polyline points={points} fill="none" stroke={up ? "#0f5a35" : "#8d2316"} strokeWidth="1.6" />
    </svg>
  );
}

const STATUS: Record<Row["status"], string> = { slip: "SLIP READY", order: "ORDER IN", position: "IN TRADE", setup: "SETUP", veto: "VETOED", watching: "watching", none: "no setup" };

function StockPlate({ row, plate, up, onOpen, onHover, compact }: {
  row: Row; plate?: Plate; up: boolean; onOpen: () => void; onHover: (on: boolean) => void; compact: boolean;
}) {
  const active = ["slip", "order", "position", "setup"].includes(row.status);
  return (
    <motion.button type="button" layout="position" data-testid={up ? "plate-gainer" : "plate-loser"} data-symbol={row.symbol}
      onClick={onOpen} onPointerEnter={() => onHover(true)} onPointerLeave={() => onHover(false)} onFocus={() => onHover(true)} onBlur={() => onHover(false)}
      className={`flex cursor-pointer items-center gap-2 overflow-hidden rounded-[3px] border-2 px-2 text-left text-ink ${up ? "border-[#1f6b43]" : "border-[#8d2316]"} ${plate ? "absolute" : "w-full py-1"}`}
      style={{
        ...(plate ? { left: plate.x, top: plate.y - plate.h / 2, width: plate.w, height: plate.h } : {}),
        background: "linear-gradient(#f6dc9a, #d7ab55 55%, #c6923b)",
        boxShadow: active ? "0 0 0 3px #f0b429, 0 4px 10px rgb(0 0 0 / .5)" : "inset 0 1px 0 rgb(255 255 255 / .6), 0 3px 8px rgb(0 0 0 / .5)",
      }}
      aria-label={`${row.symbol} ${pct(row.change)} at ${price(row.price)}. ${row.status_text}`}>
      <span className={`min-w-0 flex-1 whitespace-nowrap ${plate && plate.h < 46 ? "leading-none [&>span+span]:mt-0.5" : plate && plate.h < 68 ? "leading-[1.15]" : "leading-tight"}`}>
        <span className="flex items-baseline justify-between gap-2">
          <motion.span layoutId={`sym-${row.symbol}`} className="min-w-0 truncate text-[0.95rem] font-bold">{row.symbol}</motion.span>
          <span className={`num text-[0.875rem] font-semibold ${up ? "text-[#0b4a2b]" : "text-[#7a1a10]"}`}>
            {up ? "▲ +" : "▼ −"}<NumberFlow value={Math.abs(row.change)} format={{ minimumFractionDigits: 2 }} />%
          </span>
        </span>
        {!(plate && plate.h < 40) && <span className="flex items-baseline justify-between gap-2">
          <span className="num text-[0.875rem]">₹<NumberFlow value={row.price} locales="en-IN" format={{ minimumFractionDigits: 2 }} /></span>
          <span className="num text-[0.875rem]" title={`Relative volume over ${row.relvol_sessions} earlier sessions`}>{row.relvol.toFixed(1)}× vol</span>
        </span>}
        {(!compact || (plate && plate.h > 62)) && (
          <span className="block truncate text-[0.875rem] font-semibold" title={`${row.sector}. ${row.status_text}`}>{row.status === "none" || row.status === "watching" ? row.sector : `${STATUS[row.status]}${row.score ? ` · score ${row.score}` : ""}`}</span>
        )}
      </span>
      <span className="flex flex-none flex-col items-end gap-0.5">
        <Spark values={row.spark} up={up} w={plate && plate.w < 240 ? 40 : 56} h={plate && plate.h < 40 ? 14 : 20} />
        {compact && plate && plate.h >= 40 && plate.h <= 62 && <span className="text-[0.875rem] font-bold leading-none">{active ? STATUS[row.status].split(" ")[0] : ""}</span>}
      </span>
    </motion.button>
  );
}

/** A stamped slip travels from the stock to the Order Desk when an order fills. */
function FlyingSlip() {
  const stamped = useStore((s) => s.stamped);
  const reduce = useStore((s) => s.prefs.reduceMotion);
  const [flight, setFlight] = useState<{ n: number; symbol: string; from: DOMRect; to: DOMRect } | null>(null);
  useEffect(() => {
    if (!stamped || reduce) return;
    const from = document.querySelector(`[data-symbol="${CSS.escape(stamped.symbol)}"]`)?.getBoundingClientRect();
    const to = [...document.querySelectorAll('[data-tour="desk"] button')].at(-1)?.getBoundingClientRect();
    if (from && to) setFlight({ n: stamped.n, symbol: stamped.symbol, from, to });
  }, [stamped, reduce]);
  return (
    <AnimatePresence>
      {flight && (
        <motion.div key={flight.n} aria-hidden className="slip pointer-events-none fixed z-40 px-4 py-2" initial={{ left: flight.from.left, top: flight.from.top, rotate: 0, opacity: 1 }}
          animate={{ left: flight.to.left + 20, top: flight.to.top, rotate: -12, opacity: 0.9 }} exit={{ opacity: 0 }} transition={{ duration: 0.45, ease: "easeInOut" }}
          onAnimationComplete={() => setFlight(null)}>
          <span className="stamp text-oxblood">Filled</span> {flight.symbol}
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function RingView() {
  const state = useStore((s) => s.state)!;
  const prefs = useStore((s) => s.prefs);
  const pulse = useStore((s) => s.pulse);
  const navigate = useNavigate();
  const [ref, { w, h }] = useSize<HTMLDivElement>();
  const [hover, setHover] = useState<{ row: number; symbol: string; x: number; y: number } | null>(null);
  const [zoom, setZoom] = useState<[number, number] | null>(null);
  const compact = w > 0 && w < 760;

  const { gainers, losers } = state.lists;
  const layout = useMemo(() => layoutRiver(w || 1, h || 1, state.river, gainers, losers), [w, h, state.river, gainers, losers]);
  const rowOf = (symbol: string) => {
    const slot = layout.slots.findIndex((s) => s.key === symbol);
    return slot >= 0 ? slot : 10 + layout.threads.findIndex((s) => s.key === symbol);
  };
  const pulseRow = useMemo(() => (pulse ? { row: rowOf(pulse.symbol), n: pulse.n } : null), [pulse?.n]); // eslint-disable-line

  const open = (symbol: string, at?: [number, number]) => {
    const target = `/chart/${encodeURIComponent(symbol)}`;
    if (!at || prefs.reduceMotion || !hasWebGL || compact) {
      navigate(target);
      return;
    }
    setZoom(at);
    window.setTimeout(() => navigate(target), 380);
  };

  const detail = hover ? state.river.find((f) => f.symbol === hover.symbol) : null;
  const detailRow = hover ? [...gainers, ...losers].find((r) => r.symbol === hover.symbol) : null;
  const picking = gainers.length + losers.length > 0;

  const plates = (rows: Row[], up: boolean, offset: number) =>
    rows.map((row, i) => {
      const plate = compact ? undefined : layout.plates[offset + i];
      return (
        <StockPlate key={row.symbol} row={row} up={up} plate={plate} compact={h < 660}
          onOpen={() => open(row.symbol, plate ? [plate.x + 40, plate.y] : undefined)}
          onHover={(on) => setHover(on && plate ? { row: offset + i, symbol: row.symbol, x: plate.x - 290, y: plate.y - 40 } : null)} />
      );
    });

  // on a phone the whole page scrolls, with the replay controls first
  return (
    <div className="flex h-full flex-col overflow-y-auto lg:overflow-hidden">
      <DeskBar />
      <NowLine />
      <div className="flex flex-none flex-col lg:min-h-0 lg:flex-1 lg:flex-row lg:overflow-hidden">
        <section data-tour="river" aria-label="The Money River" className="relative flex min-h-[560px] min-w-0 flex-1 flex-col lg:min-h-0">
          <div ref={ref} className={`relative overflow-hidden ${compact ? "h-[250px] flex-none" : "min-h-0 flex-1"}`} data-testid="river"
            onPointerMove={(e) => {
              if (compact || (e.target as HTMLElement).closest("button")) return;
              const box = e.currentTarget.getBoundingClientRect();
              const hit = nearest(layout, e.clientX - box.left, e.clientY - box.top);
              setHover(hit ? { row: hit.slot, symbol: hit.stream.key, x: e.clientX - box.left + 14, y: e.clientY - box.top + 12 } : null);
            }}
            onPointerLeave={() => setHover(null)}
            onClick={(e) => {
              if ((e.target as HTMLElement).closest("button") || !hover) return;
              open(hover.symbol, [hover.x, hover.y]);
            }}
            style={{ cursor: hover ? "pointer" : "default" }}>
            {w > 0 && h > 0 && (
              compact || !hasWebGL ? (
                <div className="absolute inset-x-0 top-0">
                  <RiverSvg layout={compact ? layoutRiver(w + 214, 250, state.river, gainers, losers) : layout} width={w} height={compact ? 250 : h} focus={hover?.row ?? -1} animate={!prefs.reduceMotion} />
                </div>
              ) : (
                <div className="absolute inset-0">
                  <Suspense fallback={null}>
                    <River layout={layout} width={w} height={h} focus={hover?.row ?? -1} pulse={pulseRow} zoomTo={zoom} quality={prefs.quality} />
                  </Suspense>
                </div>
              )
            )}

            {!compact && !zoom && (
              <>
                <div className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 text-center" style={{ left: layout.source[0], top: layout.source[1] }}>
                  <div className="board relative px-3 py-2">
                    {!prefs.reduceMotion && <><span className="ripple" aria-hidden /><span className="ripple" style={{ animationDelay: "1.4s" }} aria-hidden /></>}
                    <div className="title text-xl text-taxi">{state.universe.replace("NIFTY", "Nifty ")}</div>
                    <div className="num text-[0.875rem]">{state.river.length} stocks</div>
                    <div className="hindi text-brass">बाज़ार</div>
                  </div>
                </div>
                <span className="pointer-events-none absolute right-3 top-1 font-slip up">▲ Strongest 5 · may be bought</span>
                <span className="pointer-events-none absolute bottom-1 right-3 font-slip down">▼ Weakest 5 · may be shorted</span>
              </>
            )}
            {!compact && !zoom && plates(gainers, true, 0)}
            {!compact && !zoom && plates(losers, false, 5)}
            {!compact && (
              <p className="pointer-events-none absolute bottom-1 left-3 m-0 max-w-[46%] rounded-sm bg-ink/75 px-2 py-0.5 text-[0.875rem]">
                Wider stream = busier stock. It shows <strong>activity, not actual buy or sell orders</strong>.
              </p>
            )}
            {!picking && (
              <div className="pointer-events-none absolute left-1/2 top-1/3 -translate-x-1/2 text-center">
                <p className="slip m-0 px-5 py-3">
                  {state.booting ? "Loading market data…" : state.river.length === 0 ? "No prices yet." : "No stock qualifies yet. Picking starts at 09:45; a day with no trade is a valid result."}
                </p>
              </div>
            )}
            <AnimatePresence>
              {hover && detail && (
                <motion.div className="slip pointer-events-none absolute z-20 w-[272px] p-3" role="tooltip" data-testid="detail-slip"
                  style={{ left: Math.max(4, Math.min(hover.x, w - 280)), top: Math.max(4, Math.min(hover.y, h - 150)) }}
                  initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.18 }}>
                  <div className="flex justify-between"><strong className="text-lg">{detail.symbol}</strong><span className={`num ${tone(detail.change)}`}>{pct(detail.change)}</span></div>
                  <div className="num">₹{price(detail.price)} · {(detail.share * 100).toFixed(1)}% of flow</div>
                  <div>{detail.sector}</div>
                  {detailRow && (
                    <>
                      <div className="num">Gap {detailRow.gap.toFixed(2)}% · turnover ₹{detailRow.turnover_cr} cr</div>
                      <div className="num">Range {price(detailRow.low)} – {price(detailRow.high)}</div>
                      <div>{detailRow.status_text}</div>
                    </>
                  )}
                </motion.div>
              )}
            </AnimatePresence>
          </div>
          {compact && (
            <div className="grid gap-1.5 p-2 sm:grid-cols-2">
              <p className="m-0 text-[0.875rem] sm:col-span-2">Stream width is activity, not actual buy or sell orders.</p>
              <div className="grid content-start gap-1.5"><h2 className="m-0 font-slip up">▲ Gainers</h2>{plates(gainers, true, 0)}</div>
              <div className="grid content-start gap-1.5"><h2 className="m-0 font-slip down">▼ Losers</h2>{plates(losers, false, 5)}</div>
            </div>
          )}
        </section>

        <aside data-tour="slips" aria-label="Trade slips" className="flex w-full flex-none flex-col gap-2 overflow-y-auto border-brass/60 bg-ink/45 p-2 lg:w-[292px] lg:border-l 2xl:w-[340px]">
          <h2 className="title m-0 text-lg text-taxi">Your trades</h2>
          {state.trades.length === 0 && (
            <p className="m-0 border border-dashed border-brass/70 p-3 text-[0.875rem]">
              Nothing to decide. A trade slip appears here when the Setup Hunter finds a complete setup and the Risk Guard allows it. For frequent demo trades, open Strategies.
              {state.removed > 0 && ` ${state.removed} stocks were filtered out on this candle.`}
            </p>
          )}
          <AnimatePresence initial={false}>
            {state.trades.map((t) => <SlipCard key={t.id} trade={t} compact />)}
          </AnimatePresence>
          <Earlier trades={[...state.recent].reverse().slice(0, 5)} />
          <WhyNot rows={[...gainers, ...losers]} />
        </aside>
      </div>
      <div className="order-first flex-none lg:order-none"><ReplayBar /></div>
      <FlyingSlip />
    </div>
  );
}

function Earlier({ trades }: { trades: Trade[] }) {
  if (!trades.length) return null;
  return (
    <div className="flex-none text-[0.875rem]">
      <h3 className="m-0 font-slip text-[0.95rem] text-brass">Earlier today</h3>
      <ul className="m-0 list-none p-0">
        {trades.map((t) => (
          <li key={t.id} className="flex items-baseline justify-between gap-2 border-b border-brass/30 py-0.5">
            <span><strong>{t.symbol}</strong> {t.side === "LONG" ? "▲ buy" : "▼ short"}</span>
            {t.state === "CLOSED" ? <span className={`num ${tone(t.net)}`}>net {signed(t.net)}</span> : <span className="text-cream/80">{t.state.toLowerCase()}</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** One plain sentence: what is happening, and what the user can do about it. */
function NowLine() {
  const state = useStore((s) => s.state)!;
  const pending = state.trades.filter((t) => t.state === "PENDING");
  const open = state.trades.filter((t) => t.state === "OPEN");
  const working = state.trades.filter((t) => t.state === "WORKING");
  const names = (list: Trade[]) => list.map((t) => t.symbol).join(", ");
  const replay = state.badge === "REPLAY" || state.badge === "SYNTHETIC";
  const text = state.booting ? "Loading market data…"
    : state.kill.on ? "The Closing Bell is on: nothing new will be placed until you release it."
    : pending.length && !state.auto ? `Your turn: Approve or Tear up the slip for ${names(pending)}.`
    : open.length ? `In a trade: ${names(open)}. The stop and targets are handled for you.${replay ? " Press Play to see how it goes." : ""}`
    : working.length ? `Order waiting for ${names(working)}. It fills only if price trades through the entry.`
    : state.replay.searching ? "Searching forward for the next setup…"
    : replay && !state.replay.playing ? "No trade right now. Press Next setup to jump to one, or Play to watch the day."
    : "Watching the 10 picked stocks. A slip appears on the right when a setup is complete.";
  return (
    <p data-testid="now" aria-live="polite" className={`m-0 flex-none px-3 py-0.5 text-[0.95rem] ${pending.length && !state.auto ? "bg-taxi font-semibold text-ink" : "bg-[#0a1c17] text-cream"}`}>
      {state.strategy === "momentum" && (
        <Link to="/market" className="mr-2 inline-block rounded-sm bg-signal px-1.5 font-bold text-ink no-underline" title="Frequent dummy trades for demonstration. Not counted in your results. Click to change.">
          DEMO STRATEGY · not counted
        </Link>
      )}
      <span className="mr-2 font-slip">Now:</span>{text}
    </p>
  );
}

function WhyNot({ rows }: { rows: Row[] }) {
  const navigate = useNavigate();
  const list = rows.filter((r) => r.status === "none" || r.status === "veto");
  if (!list.length) return null;
  return (
    <details className="ledger flex-none p-2 pl-9 text-[0.875rem]">
      <summary className="cursor-pointer font-slip text-[0.95rem]">Why no trade? ({list.length} stocks)</summary>
      {list.map((r) => (
        <button key={r.symbol} type="button" className="block w-full cursor-pointer border-0 bg-transparent p-0 py-0.5 text-left hover:underline" onClick={() => navigate(`/chart/${encodeURIComponent(r.symbol)}`)}>
          <strong>{r.symbol}</strong> {r.status_text}
        </button>
      ))}
    </details>
  );
}
