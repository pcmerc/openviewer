import { Table2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type ScalpMap, type Spectrum, type StudyDetail } from "../api";
import { channelGroup } from "../channels";
import { ELECTRODE_POS, rgb, scaleColor } from "../electrodes";
import { fmtTime } from "../time";

type Tab = "spectrum" | "map";
const BAND_LABEL: Record<string, string> = { delta: "δ", theta: "θ", alpha: "α", beta: "β", total: "0.5–30 Hz" };
const BAND_NAME: Record<string, string> = { delta: "Delta", theta: "Theta", alpha: "Alpha", beta: "Beta", total: "Total" };

/** Spectrum and scalp map for the page on screen, or for a measured stretch. */
export default function AnalysisDialog({
  study,
  montage,
  page,
  measured,
  cursor,
  filters,
  timeFormat,
  onClose,
}: {
  study: StudyDetail;
  montage: string;
  page: { start: number; duration: number };
  measured: { start: number; duration: number } | null;
  cursor: number | null;
  filters: { lff: number | null; hff: number | null; notch: number | null };
  timeFormat: "clock" | "elapsed";
  onClose: () => void;
}) {
  const [tab, setTab] = useState<Tab>("spectrum");
  const [useMeasure, setUseMeasure] = useState(!!measured && measured.duration >= 1);
  const range = useMeasure && measured && measured.duration >= 1 ? measured : page;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal card analysis-dialog" role="dialog" aria-labelledby="an-title">
        <div className="modal-head">
          <h3 id="an-title">Analysis</h3>
          <div className="seg" role="tablist">
            <button role="tab" aria-selected={tab === "spectrum"} className={tab === "spectrum" ? "on" : ""} onClick={() => setTab("spectrum")}>Spectrum</button>
            <button role="tab" aria-selected={tab === "map"} className={tab === "map" ? "on" : ""} onClick={() => setTab("map")}>Scalp map</button>
          </div>
          <span className="spacer" />
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        <div className="analysis-range">
          <span>
            {fmtTime(study, range.start, timeFormat)} – {fmtTime(study, range.start + range.duration, timeFormat)}
            <span className="faint"> · {range.duration.toFixed(range.duration < 10 ? 1 : 0)} s</span>
          </span>
          <div className="seg">
            <button className={!useMeasure ? "on" : ""} onClick={() => setUseMeasure(false)}>This page</button>
            <button
              className={useMeasure ? "on" : ""}
              disabled={!measured || measured.duration < 1}
              title={measured ? (measured.duration < 1 ? "Measure at least 1 second" : "The stretch you measured on the EEG") : "Drag on a channel to measure a stretch first"}
              onClick={() => setUseMeasure(true)}
            >
              Measured stretch
            </button>
          </div>
        </div>
        {tab === "spectrum" ? (
          <SpectrumTab study={study} montage={montage} range={range} notch={filters.notch} />
        ) : (
          <MapTab study={study} range={range} cursor={cursor} filters={filters} timeFormat={timeFormat} />
        )}
        <div className="faint" style={{ fontSize: 12 }}>
          {tab === "spectrum"
            ? "Welch spectrum of each channel in the current montage, without the display's low and high filters (the notch is applied)."
            : "Common average reference of the scalp electrodes. Values between electrodes are interpolated."}
        </div>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ spectrum

interface Series {
  name: string;
  color: string;
  db: number[];
}

function SpectrumTab({ study, montage, range, notch }: { study: StudyDetail; montage: string; range: { start: number; duration: number }; notch: number | null }) {
  const [data, setData] = useState<Spectrum | null>(null);
  const [err, setErr] = useState("");
  const [extra, setExtra] = useState("");
  const [table, setTable] = useState(false);

  useEffect(() => {
    let alive = true;
    setErr("");
    api
      .spectrum(study.id, { start: range.start, duration: Math.min(range.duration, 300), montage, notch })
      .then((d) => alive && setData(d))
      .catch((e) => alive && setErr((e as Error).message));
    return () => {
      alive = false;
    };
  }, [study.id, range.start, range.duration, montage, notch]);

  const series = useMemo<Series[]>(() => {
    if (!data) return [];
    const avg = (rows: number[][]) => data.freqs.map((_, i) => 10 * Math.log10(rows.reduce((a, r) => a + r[i], 0) / rows.length + 1e-6));
    const by = (g: string) => data.channels.filter((c) => channelGroup(c.label) === g).map((c) => c.psd);
    const out: Series[] = [];
    const L = by("left"), R = by("right");
    if (L.length) out.push({ name: "Left", color: "var(--series-1)", db: avg(L) });
    if (R.length) out.push({ name: "Right", color: "var(--series-2)", db: avg(R) });
    if (!out.length) {
      const eeg = data.channels.filter((c) => channelGroup(c.label) !== "other").map((c) => c.psd);
      if (eeg.length) out.push({ name: "All EEG", color: "var(--series-1)", db: avg(eeg) });
    }
    const ch = data.channels.find((c) => c.label === extra);
    if (ch) out.push({ name: ch.label, color: "var(--series-3)", db: ch.psd.map((v) => 10 * Math.log10(v + 1e-6)) });
    return out;
  }, [data, extra]);

  if (err) return <div className="error-banner">{err}</div>;
  if (!data) return <div className="empty analysis-body">Calculating…</div>;
  return (
    <div className="analysis-body">
      <div className="analysis-tools">
        <div className="legend">
          {series.map((s) => (
            <span key={s.name}><i style={{ background: s.color }} />{s.name === "Left" || s.name === "Right" ? `${s.name} hemisphere (mean)` : s.name}</span>
          ))}
        </div>
        <span className="spacer" />
        <label className="ctl-inline">
          Also show
          <select className="select sm" value={extra} onChange={(e) => setExtra(e.target.value)} aria-label="Also show channel">
            <option value="">no single channel</option>
            {data.channels.map((c) => <option key={c.label} value={c.label}>{c.label}</option>)}
          </select>
        </label>
        <button className={`btn sm ${table ? "active" : ""}`} onClick={() => setTable((x) => !x)}><Table2 size={14} /> Table</button>
      </div>
      <SpectrumChart freqs={data.freqs} bands={data.bands} series={series} />
      {table && (
        <div className="analysis-table">
          <table className="tbl">
            <thead>
              <tr>
                <th>Channel</th>
                {Object.keys(data.bands).map((b) => <th key={b} className="num">{BAND_NAME[b]} %</th>)}
                <th className="num">Peak Hz</th>
                <th className="num">0.5–30 Hz µV²</th>
              </tr>
            </thead>
            <tbody>
              {data.channels.map((c) => (
                <tr key={c.label}>
                  <td className="mono">{c.label}</td>
                  {Object.keys(data.bands).map((b) => <td key={b} className="num">{(100 * (c.relative[b] ?? 0)).toFixed(0)}</td>)}
                  <td className="num">{c.peak_hz ?? "—"}</td>
                  <td className="num">{Object.values(c.band_power).reduce((a, v) => a + v, 0).toFixed(0)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

const W = 760, H = 300, PAD = { l: 48, r: 96, t: 22, b: 32 };

function SpectrumChart({ freqs, bands, series }: { freqs: number[]; bands: Record<string, [number, number]>; series: Series[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const fmax = Math.min(40, freqs[freqs.length - 1] ?? 40);
  const n = freqs.findIndex((f) => f > fmax);
  const last = n < 0 ? freqs.length : n;
  const all = series.flatMap((s) => s.db.slice(0, last));
  const lo = Math.floor((Math.min(...all, 0) - 2) / 10) * 10;
  const hi = Math.ceil((Math.max(...all, 10) + 2) / 10) * 10;
  const x = (f: number) => PAD.l + (f / fmax) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - (v - lo) / (hi - lo)) * (H - PAD.t - PAD.b);
  const path = (db: number[]) => db.slice(0, last).map((v, i) => `${i ? "L" : "M"}${x(freqs[i]).toFixed(1)},${y(v).toFixed(1)}`).join("");

  // Direct labels at the line ends, nudged apart so they never collide.
  const ends = series.map((s) => ({ s, y: y(s.db[last - 1]) })).sort((a, b) => a.y - b.y);
  for (let i = 1; i < ends.length; i++) ends[i].y = Math.max(ends[i].y, ends[i - 1].y + 14);

  const onMove = (e: React.MouseEvent) => {
    const r = svg.current!.getBoundingClientRect();
    const f = (((e.clientX - r.left) / r.width) * W - PAD.l) / (W - PAD.l - PAD.r) * fmax;
    if (f < freqs[0] - 0.5 || f > fmax + 0.5) return setHover(null);
    let best = 0;
    for (let i = 0; i < last; i++) if (Math.abs(freqs[i] - f) < Math.abs(freqs[best] - f)) best = i;
    setHover(best);
  };

  return (
    <div className="chart-wrap">
      <svg ref={svg} viewBox={`0 0 ${W} ${H}`} className="spectrum-chart" role="img" aria-label="Power spectrum" onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {Object.entries(bands).map(([b, [f0, f1]], i) => (
          <g key={b}>
            <rect x={x(f0)} y={PAD.t} width={x(Math.min(f1, fmax)) - x(f0)} height={H - PAD.t - PAD.b} className={i % 2 ? "band-b" : "band-a"} />
            <text x={(x(f0) + x(Math.min(f1, fmax))) / 2} y={PAD.t - 7} className="axis-label" textAnchor="middle">{BAND_LABEL[b]}</text>
          </g>
        ))}
        {Array.from({ length: (hi - lo) / 10 + 1 }, (_, k) => lo + k * 10).map((v) => (
          <g key={v}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} className="grid" />
            <text x={PAD.l - 8} y={y(v) + 4} className="axis-label" textAnchor="end">{v}</text>
          </g>
        ))}
        {Array.from({ length: Math.floor(fmax / 5) + 1 }, (_, k) => k * 5).map((f) => (
          <text key={f} x={x(f)} y={H - PAD.b + 18} className="axis-label" textAnchor="middle">{f}</text>
        ))}
        <text x={W - PAD.r} y={H - 4} className="axis-label" textAnchor="end">Hz</text>
        <text x={PAD.l - 8} y={PAD.t - 7} className="axis-label" textAnchor="end">dB</text>
        {series.map((s) => (
          <path key={s.name} d={path(s.db)} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" />
        ))}
        {ends.map(({ s, y: ly }) => (
          <g key={s.name}>
            <circle cx={W - PAD.r + 8} cy={ly} r={4} fill={s.color} />
            <text x={W - PAD.r + 16} y={ly + 4} className="direct-label">{s.name}</text>
          </g>
        ))}
        {hover !== null && (
          <g>
            <line x1={x(freqs[hover])} x2={x(freqs[hover])} y1={PAD.t} y2={H - PAD.b} className="crosshair" />
            {series.map((s) => (
              <circle key={s.name} cx={x(freqs[hover])} cy={y(s.db[hover])} r={4} fill={s.color} className="marker" />
            ))}
          </g>
        )}
        <rect x={PAD.l} y={PAD.t} width={W - PAD.l - PAD.r} height={H - PAD.t - PAD.b} fill="transparent" />
      </svg>
      {hover !== null && (
        <div className="chart-tip" style={{ left: `${(x(freqs[hover]) / W) * 100}%` }}>
          <b>{freqs[hover].toFixed(1)} Hz</b>
          {series.map((s) => (
            <div key={s.name}><i style={{ background: s.color }} />{s.name} <span className="mono">{s.db[hover].toFixed(1)} dB</span></div>
          ))}
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ scalp map

function MapTab({
  study, range, cursor, filters, timeFormat,
}: {
  study: StudyDetail;
  range: { start: number; duration: number };
  cursor: number | null;
  filters: { lff: number | null; hff: number | null; notch: number | null };
  timeFormat: "clock" | "elapsed";
}) {
  const [mode, setMode] = useState<"voltage" | "power">("power");
  const [band, setBand] = useState("alpha");
  const [data, setData] = useState<ScalpMap | null>(null);
  const [err, setErr] = useState("");
  const [table, setTable] = useState(false);
  const at = cursor !== null && cursor >= range.start && cursor <= range.start + range.duration ? cursor : range.start + range.duration / 2;

  useEffect(() => {
    let alive = true;
    setErr("");
    const p = mode === "voltage"
      ? { mode, t: Number(at.toFixed(3)), ...filters }
      : { mode, start: Number(range.start.toFixed(3)), duration: Number(Math.min(300, Math.max(1, range.duration)).toFixed(3)), band, ...filters };
    api.scalpMap(study.id, p).then((d) => alive && setData(d)).catch((e) => alive && setErr((e as Error).message));
    return () => {
      alive = false;
    };
  }, [study.id, mode, band, at, range.start, range.duration, filters.lff, filters.hff, filters.notch]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="analysis-body">
      <div className="analysis-tools">
        <div className="seg">
          <button className={mode === "power" ? "on" : ""} onClick={() => setMode("power")}>Band power</button>
          <button className={mode === "voltage" ? "on" : ""} onClick={() => setMode("voltage")}>Voltage at a moment</button>
        </div>
        {mode === "power" ? (
          <select className="select sm" aria-label="Band" value={band} onChange={(e) => setBand(e.target.value)}>
            {Object.keys(BAND_LABEL).map((b) => (
              <option key={b} value={b}>{BAND_NAME[b]}{b === "total" ? " (0.5–30 Hz)" : ""}</option>
            ))}
          </select>
        ) : (
          <span className="faint" style={{ fontSize: 12.5 }}>
            at {fmtTime(study, at, timeFormat, 2)} {cursor !== null && cursor === at ? "(the comment cursor)" : "(middle of the range; click the EEG to choose)"}
          </span>
        )}
        <span className="spacer" />
        <button className={`btn sm ${table ? "active" : ""}`} onClick={() => setTable((x) => !x)}><Table2 size={14} /> Table</button>
      </div>
      {err ? <div className="error-banner">{err}</div> : !data ? <div className="empty">Calculating…</div> : (
        <div className="map-row">
          <TopoMap data={data} />
          {table && (
            <div className="analysis-table" style={{ flex: 1 }}>
              <table className="tbl">
                <thead><tr><th>Electrode</th><th className="num">{data.mode === "voltage" ? "µV" : "µV²"}</th></tr></thead>
                <tbody>
                  {[...data.electrodes].sort((a, b) => b.value - a.value).map((e) => (
                    <tr key={e.name}><td className="mono">{e.label}</td><td className="num">{e.value.toFixed(1)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const SIZE = 300;

function TopoMap({ data }: { data: ScalpMap }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const bar = useRef<HTMLCanvasElement>(null);
  const [hover, setHover] = useState<{ x: number; y: number; label: string; value: number } | null>(null);
  const placed = data.electrodes.filter((e) => ELECTRODE_POS[e.name]);
  const skipped = data.electrodes.length - placed.length;
  const diverging = data.mode === "voltage";
  const max = Math.max(...placed.map((e) => Math.abs(e.value)), 1e-6);
  const min = diverging ? -max : Math.min(...placed.map((e) => e.value));
  const top = diverging ? max : Math.max(...placed.map((e) => e.value));
  const px = (p: [number, number]) => [SIZE / 2 + p[0] * SIZE * 0.42, SIZE / 2 - p[1] * SIZE * 0.42] as const;

  useEffect(() => {
    const dark = document.documentElement.dataset.theme !== "light";
    const color = scaleColor(diverging ? "diverging" : "sequential", dark);
    const c = canvas.current!;
    const dpr = window.devicePixelRatio || 1;
    c.width = SIZE * dpr;
    c.height = SIZE * dpr;
    const ctx = c.getContext("2d")!;
    const res = 120;
    const img = ctx.createImageData(res, res);
    const pts = placed.map((e) => ({ p: ELECTRODE_POS[e.name], v: e.value }));
    for (let j = 0; j < res; j++) {
      for (let i = 0; i < res; i++) {
        const gx = ((i + 0.5) / res - 0.5) / 0.42, gy = -((j + 0.5) / res - 0.5) / 0.42;
        if (gx * gx + gy * gy > 1) continue;
        // Inverse-distance weighting between electrodes.
        let num = 0, den = 0, exact: number | null = null;
        for (const q of pts) {
          const d2 = (q.p[0] - gx) ** 2 + (q.p[1] - gy) ** 2;
          if (d2 < 1e-6) { exact = q.v; break; }
          const w = 1 / (d2 * d2);
          num += w * q.v;
          den += w;
        }
        const v = exact ?? num / den;
        const k = top === min ? 0.5 : (v - min) / (top - min);
        const [r, g, b] = color(k);
        const o = (j * res + i) * 4;
        img.data[o] = r; img.data[o + 1] = g; img.data[o + 2] = b; img.data[o + 3] = 255;
      }
    }
    const tmp = document.createElement("canvas");
    tmp.width = res;
    tmp.height = res;
    tmp.getContext("2d")!.putImageData(img, 0, 0);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, SIZE, SIZE);
    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(tmp, 0, 0, SIZE, SIZE);

    const b = bar.current!;
    b.width = 200 * dpr;
    b.height = 10 * dpr;
    const bctx = b.getContext("2d")!;
    for (let i = 0; i < 200 * dpr; i++) {
      bctx.fillStyle = rgb(color(i / (200 * dpr)));
      bctx.fillRect(i, 0, 1, 10 * dpr);
    }
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

  const fmt = (v: number) => (Math.abs(v) >= 100 ? v.toFixed(0) : v.toFixed(1));
  return (
    <div className="topo">
      <div className="topo-plot" style={{ width: SIZE, height: SIZE }}>
        <canvas ref={canvas} style={{ width: SIZE, height: SIZE }} />
        <svg viewBox={`0 0 ${SIZE} ${SIZE}`} width={SIZE} height={SIZE}
          onMouseMove={(e) => {
            const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
            const mx = e.clientX - r.left, my = e.clientY - r.top;
            let best: typeof hover = null, bd = 16 ** 2;
            for (const el of placed) {
              const [ex, ey] = px(ELECTRODE_POS[el.name]);
              const d = (ex - mx) ** 2 + (ey - my) ** 2;
              if (d < bd) { bd = d; best = { x: ex, y: ey, label: el.label, value: el.value }; }
            }
            setHover(best);
          }}
          onMouseLeave={() => setHover(null)}
          role="img"
          aria-label={`Scalp map of ${data.mode === "voltage" ? "voltage" : `${data.band} power`}`}
        >
          <circle cx={SIZE / 2} cy={SIZE / 2} r={SIZE * 0.42} className="head" />
          <path d={`M${SIZE / 2 - 12},${SIZE / 2 - SIZE * 0.42 + 2} L${SIZE / 2},${SIZE / 2 - SIZE * 0.42 - 12} L${SIZE / 2 + 12},${SIZE / 2 - SIZE * 0.42 + 2}`} className="head" />
          <ellipse cx={SIZE / 2 - SIZE * 0.42 - 5} cy={SIZE / 2} rx={6} ry={18} className="head" />
          <ellipse cx={SIZE / 2 + SIZE * 0.42 + 5} cy={SIZE / 2} rx={6} ry={18} className="head" />
          {placed.map((e) => {
            const [ex, ey] = px(ELECTRODE_POS[e.name]);
            return (
              <g key={e.name}>
                <circle cx={ex} cy={ey} r={2.5} className="elec" />
                <text x={ex} y={ey - 5} textAnchor="middle" className="elec-label">{e.label}</text>
              </g>
            );
          })}
          {hover && <circle cx={hover.x} cy={hover.y} r={6} className="elec-hover" />}
        </svg>
        {hover && (
          <div className="chart-tip" style={{ left: hover.x, top: hover.y + 12 }}>
            <b>{hover.label}</b> <span className="mono">{hover.value.toFixed(1)} {data.unit}</span>
          </div>
        )}
      </div>
      <div className="colorbar">
        <span className="mono">{fmt(min)}</span>
        <canvas ref={bar} style={{ width: 200, height: 10 }} />
        <span className="mono">{fmt(top)}</span>
        <span className="faint">{data.unit}{diverging ? " (negative · 0 · positive)" : ` · ${BAND_NAME[data.band ?? "total"]} power`}</span>
      </div>
      {skipped > 0 && <div className="faint" style={{ fontSize: 12 }}>{skipped} electrode{skipped > 1 ? "s" : ""} without a standard position not shown.</div>}
    </div>
  );
}
