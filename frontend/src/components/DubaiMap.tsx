"use client";

import { useState } from "react";
import { useAnimatedNumber } from "@/hooks/useAnimatedNumber";
import type { Zone } from "@/lib/types";

interface Props {
  zones: Zone[];
  tick?: number;
  simTime?: string;
  actuating?: { step: number; total: number } | null;
}

// ---- projection: lat/lon -> SVG viewBox (1000 x 700), ~35.4 px per km ----------
const W = 1000;
const H = 700;
const project = (lat: number, lon: number) => ({
  x: ((lon - 55.06) / 0.28) * W,
  y: ((25.235 - lat) / 0.179) * H,
});

const FALLBACK = "#334155";

// Arabian Gulf coastline (sea to the north-west, land to the south-east)
const COAST = [
  [60, 700], [150, 650], [254, 578], [300, 525], [370, 455], [464, 398],
  [540, 320], [600, 225], [643, 160], [700, 95], [760, 35], [800, 0],
];
const COAST_PATH = "M " + COAST.map(([x, y]) => `${x} ${y}`).join(" L ");
const LAND_PATH = `${COAST_PATH} L 1000 0 L 1000 700 L 60 700 Z`;

// Sheikh Zayed Road (E11) Salik corridor, bottom-left (Jebel Ali) -> top-right (Deira)
const E11 = "M 235 700 C 300 640, 380 560, 450 500 S 600 360, 660 290 S 740 190, 800 120";
// corridor split by arc-length (pathLength=100): Marina | Business Bay | Downtown
const SEGMENTS: { zone: string; dash: string }[] = [
  { zone: "dubai_marina", dash: "45 100" },
  { zone: "business_bay", dash: "0 45 41 100" },
  { zone: "downtown_dubai", dash: "0 86 14 100" },
];
const SALIK_GATES = [
  { x: 279, y: 660, zone: "dubai_marina", name: "Al Barsha" },
  { x: 705, y: 236, zone: "business_bay", name: "Business Bay Xing" },
  { x: 742, y: 190, zone: "downtown_dubai", name: "Al Safa" },
];

// Palm Jumeirah: trunk + crescent + fronds (computed once, deterministic)
const PALM = { cx: 222, cy: 460 };
const PALM_FRONDS = Array.from({ length: 16 }, (_, i) => {
  const a = (i * 22.5 * Math.PI) / 180;
  return {
    x1: PALM.cx + 10 * Math.cos(a),
    y1: PALM.cy + 10 * Math.sin(a),
    x2: PALM.cx + 60 * Math.cos(a),
    y2: PALM.cy + 60 * Math.sin(a),
    skip: Math.abs(((i * 22.5 - 45 + 540) % 360) - 180) < 12, // gap where the trunk enters
  };
});

const LABEL: Record<string, { dx: number; dy: number; anchor: "start" | "end" }> = {
  dubai_marina: { dx: 26, dy: 5, anchor: "start" },
  business_bay: { dx: -26, dy: 5, anchor: "end" },
  downtown_dubai: { dx: 26, dy: 4, anchor: "start" },
};

function Pulse({ color, status }: { color: string; status: Zone["status"] }) {
  if (status === "green") return null;
  const dur = status === "red" ? 1.6 : 2.6;
  return (
    <>
      {[0, dur / 2].map((begin) => (
        <circle key={begin} r="14" fill="none" strokeWidth="2" className="transition-all duration-700" style={{ stroke: color }}>
          <animate attributeName="r" values="14;52" dur={`${dur}s`} begin={`${begin}s`} repeatCount="indefinite" />
          <animate attributeName="opacity" values="0.8;0" dur={`${dur}s`} begin={`${begin}s`} repeatCount="indefinite" />
        </circle>
      ))}
    </>
  );
}

/** A tooltip reading that glides to new telemetry instead of snapping (ambient pulses, recovery ticks). */
function TelemetryValue({ value, digits, prefix = "", suffix = "" }: { value: number; digits: number; prefix?: string; suffix?: string }) {
  const shown = useAnimatedNumber(value, 900);
  return (
    <>
      {prefix}
      {shown.toFixed(digits)}
      {suffix}
    </>
  );
}

function Tooltip({ zone }: { zone: Zone }) {
  const { x, y } = project(zone.lat, zone.lon);
  const w = 232;
  const h = 132;
  const left = x > 600;
  const tx = left ? x - 34 - w : x + 34;
  const ty = Math.min(H - h - 10, Math.max(10, y - h / 2));
  const rows: { label: string; value: number; digits: number; prefix?: string; suffix?: string }[] = [
    { label: "DEWA substation load", value: zone.dewa_load_pct, digits: 1, suffix: " %" },
    { label: "Salik congestion", value: zone.salik_congestion_pct, digits: 1, suffix: " %" },
    { label: "Metro headway", value: zone.metro_headway_min, digits: 2, suffix: " min" },
    { label: "Ambient temp", value: zone.ambient_temp_c, digits: 1, suffix: " °C" },
    { label: "Salik toll", value: zone.salik_toll_aed, digits: 2, prefix: "AED " },
  ];
  return (
    <g transform={`translate(${tx} ${ty})`} pointerEvents="none">
      <rect width={w} height={h} rx="6" fill="#050b14" fillOpacity="0.94" strokeWidth="1.5" className="transition-all duration-700" style={{ stroke: zone.color }} />
      <circle cx="14" cy="17" r="5" className="transition-all duration-700" style={{ fill: zone.color }} />
      <text x="26" y="21" fill="#e2e8f0" fontSize="13" fontWeight="700" letterSpacing="1">
        {zone.name.toUpperCase()}
      </text>
      <text x={w - 12} y="21" textAnchor="end" fontSize="10" fontWeight="700" letterSpacing="1.5" className="transition-all duration-700" style={{ fill: zone.color }}>
        {zone.status.toUpperCase()}
      </text>
      <line x1="12" x2={w - 12} y1="30" y2="30" stroke="#ffffff" strokeOpacity="0.12" />
      {rows.map((r, i) => (
        <g key={r.label} transform={`translate(0 ${48 + i * 20})`}>
          <text x="14" fill="#94a3b8" fontSize="11">{r.label}</text>
          <text x={w - 14} textAnchor="end" fill="#f1f5f9" fontSize="12" fontWeight="600" fontFamily="var(--font-geist-mono), monospace">
            <TelemetryValue {...r} />
          </text>
        </g>
      ))}
    </g>
  );
}

export default function DubaiMap({ zones, tick, simTime, actuating }: Props) {
  const [hovered, setHovered] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const byId = Object.fromEntries(zones.map((z) => [z.zone_id, z]));
  const colorOf = (id: string) => byId[id]?.color ?? FALLBACK;
  const active = byId[hovered ?? selected ?? ""];

  return (
    <div className="relative h-full w-full overflow-hidden bg-[#03070d]">
      <svg viewBox={`0 0 ${W} ${H}`} preserveAspectRatio="xMidYMid meet" className="h-full w-full" onClick={() => setSelected(null)}>
        <defs>
          <pattern id="grid" width="50" height="50" patternUnits="userSpaceOnUse">
            <path d="M 50 0 L 0 0 0 50" fill="none" stroke="#38bdf8" strokeOpacity="0.07" strokeWidth="1" />
          </pattern>
          <filter id="blur6" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="6" />
          </filter>
          <filter id="blur2" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="2" />
          </filter>
          <linearGradient id="sweepEdge" x1="0" y1="0" x2="1" y2="0">
            <stop offset="0" stopColor="#22d3ee" stopOpacity="0" />
            <stop offset="1" stopColor="#22d3ee" stopOpacity="0.55" />
          </linearGradient>
          <radialGradient id="vignette" cx="50%" cy="50%" r="75%">
            <stop offset="60%" stopColor="#000" stopOpacity="0" />
            <stop offset="100%" stopColor="#000" stopOpacity="0.65" />
          </radialGradient>
        </defs>

        {/* sea + land */}
        <rect width={W} height={H} fill="#040b14" />
        <path d={LAND_PATH} fill="#0a1626" />
        <rect width={W} height={H} fill="url(#grid)" />
        <path d={COAST_PATH} fill="none" stroke="#22d3ee" strokeOpacity="0.35" strokeWidth="6" filter="url(#blur6)" />
        <path d={COAST_PATH} fill="none" stroke="#67e8f9" strokeOpacity="0.8" strokeWidth="1.6" />

        {/* radar rings + sweep */}
        {[120, 240, 360, 480].map((r) => (
          <circle key={r} cx="500" cy="350" r={r} fill="none" stroke="#22d3ee" strokeOpacity="0.08" strokeDasharray="3 7" />
        ))}
        <g>
          <path d="M 500 350 L 1060 350 A 560 560 0 0 0 1007.5 113.3 Z" fill="#22d3ee" fillOpacity="0.06" />
          <line x1="500" y1="350" x2="1060" y2="350" stroke="url(#sweepEdge)" strokeWidth="1.5" />
          <animateTransform attributeName="transform" type="rotate" from="0 500 350" to="360 500 350" dur="10s" repeatCount="indefinite" />
        </g>

        {/* Palm Jumeirah */}
        <g stroke="#38bdf8" strokeLinecap="round" fill="none">
          <line x1="300" y1="525" x2={PALM.cx + 14} y2={PALM.cy + 14} strokeWidth="9" strokeOpacity="0.55" />
          {PALM_FRONDS.filter((f) => !f.skip).map((f, i) => (
            <line key={i} x1={f.x1} y1={f.y1} x2={f.x2} y2={f.y2} strokeWidth="6" strokeOpacity="0.5" />
          ))}
          <path d={`M ${PALM.cx - 60} ${PALM.cy + 60} A 85 85 0 0 1 ${PALM.cx + 60} ${PALM.cy - 60}`} strokeWidth="4" strokeOpacity="0.55" />
        </g>
        <text x="130" y="372" fill="#7dd3fc" fillOpacity="0.7" fontSize="11" letterSpacing="3">PALM JUMEIRAH</text>

        {/* Dubai Marina canals */}
        <path d="M 222 596 Q 255 608 292 640" fill="none" stroke="#040b14" strokeWidth="9" strokeLinecap="round" />
        <path d="M 222 596 Q 255 608 292 640" fill="none" stroke="#38bdf8" strokeOpacity="0.55" strokeWidth="2" />
        <path d="M 246 600 L 262 575 M 266 614 L 292 598" fill="none" stroke="#38bdf8" strokeOpacity="0.45" strokeWidth="2" />

        {/* Dubai Water Canal + Business Bay canal */}
        <path d="M 643 160 C 662 190, 690 205, 712 222 C 735 238, 765 228, 792 204" fill="none" stroke="#040b14" strokeWidth="10" strokeLinecap="round" />
        <path d="M 643 160 C 662 190, 690 205, 712 222 C 735 238, 765 228, 792 204" fill="none" stroke="#38bdf8" strokeOpacity="0.7" strokeWidth="2.2" />
        <text x="598" y="206" fill="#7dd3fc" fillOpacity="0.7" fontSize="10" letterSpacing="2" transform="rotate(48 598 206)">DUBAI WATER CANAL</text>

        {/* Metro Red Line (parallel to E11) */}
        <path d={E11} transform="translate(-30 -22)" fill="none" stroke="#94a3b8" strokeOpacity="0.55" strokeWidth="2" strokeDasharray="2 6" strokeLinecap="round" />
        <text x="455" y="428" fill="#94a3b8" fillOpacity="0.8" fontSize="10" letterSpacing="2" transform="rotate(-42 455 428)">DUBAI METRO · RED LINE</text>

        {/* E11 Salik corridor, colored per zone */}
        {SEGMENTS.map((s) => (
          <g key={s.zone}>
            <path d={E11} pathLength={100} fill="none" strokeWidth="12" strokeOpacity="0.45" filter="url(#blur6)" strokeDasharray={s.dash} className="transition-all duration-700" style={{ stroke: colorOf(s.zone) }} />
            <path d={E11} pathLength={100} fill="none" strokeWidth="4" strokeLinecap="butt" strokeDasharray={s.dash} className="transition-all duration-700" style={{ stroke: colorOf(s.zone) }} />
          </g>
        ))}
        <text x="505" y="470" fill="#cbd5e1" fillOpacity="0.85" fontSize="11" fontWeight="600" letterSpacing="2" transform="rotate(-42 505 470)">E11 · SHEIKH ZAYED RD · SALIK</text>

        {/* Salik gates + spurs to zone nodes */}
        {SALIK_GATES.map((g) => {
          const z = byId[g.zone];
          const n = z ? project(z.lat, z.lon) : null;
          return (
            <g key={g.name}>
              {n && (
                <line x1={n.x} y1={n.y} x2={g.x} y2={g.y} strokeWidth="2.5" strokeDasharray="4 3" className="transition-all duration-700" style={{ stroke: colorOf(g.zone) }} />
              )}
              <rect x={g.x - 6} y={g.y - 4} width="12" height="8" rx="1.5" fill="#050b14" strokeWidth="1.5" className="transition-all duration-700" style={{ stroke: colorOf(g.zone) }} />
              <text x={g.x + 10} y={g.y + 14} fill="#94a3b8" fontSize="8.5" letterSpacing="1">{g.name.toUpperCase()}</text>
            </g>
          );
        })}

        {/* sea label */}
        <text x="60" y="120" fill="#38bdf8" fillOpacity="0.35" fontSize="22" letterSpacing="12">ARABIAN GULF</text>

        {/* zone nodes */}
        {zones.map((z) => {
          const { x, y } = project(z.lat, z.lon);
          const lab = LABEL[z.zone_id] ?? { dx: 26, dy: 5, anchor: "start" as const };
          const isActive = (hovered ?? selected) === z.zone_id;
          return (
            <g
              key={z.zone_id}
              transform={`translate(${x} ${y})`}
              className="cursor-pointer"
              onMouseEnter={() => setHovered(z.zone_id)}
              onMouseLeave={() => setHovered(null)}
              onClick={(e) => {
                e.stopPropagation();
                setSelected((s) => (s === z.zone_id ? null : z.zone_id));
              }}
            >
              <Pulse color={z.color} status={z.status} />
              <circle r="26" fill="transparent" />
              <circle r="21" fill="none" strokeWidth="1" strokeOpacity={isActive ? 0.9 : 0.35} strokeDasharray="3 4" className="transition-all duration-700" style={{ stroke: z.color }} />
              <circle r="15" strokeOpacity="0.5" strokeWidth="6" className="transition-all duration-700" filter="url(#blur2)" style={{ fill: z.color, stroke: z.color }} />
              <circle r="11" stroke="#f8fafc" strokeOpacity="0.9" strokeWidth="1.5" className="transition-all duration-700" style={{ fill: z.color }} />
              <circle r="3.5" fill="#050b14" fillOpacity="0.75" />
              <text x={lab.dx} y={lab.dy - 6} textAnchor={lab.anchor} fill="#f1f5f9" fontSize="13" fontWeight="700" letterSpacing="1.5">
                {z.name.toUpperCase()}
              </text>
              <text x={lab.dx} y={lab.dy + 10} textAnchor={lab.anchor} fontSize="11" fontWeight="600" fontFamily="var(--font-geist-mono), monospace" className="transition-all duration-700" style={{ fill: z.color }}>
                DEWA {z.dewa_load_pct.toFixed(0)}% · SALIK {z.salik_congestion_pct.toFixed(0)}%
              </text>
            </g>
          );
        })}

        {/* Burj Khalifa marker */}
        {byId.downtown_dubai && (() => {
          const { x, y } = project(byId.downtown_dubai.lat, byId.downtown_dubai.lon);
          return <path d={`M ${x + 14} ${y - 12} l 3 -14 l 3 14 z`} fill="#e2e8f0" fillOpacity="0.75" />;
        })()}

        {active && <Tooltip key={active.zone_id} zone={active} />}
        <rect width={W} height={H} fill="url(#vignette)" pointerEvents="none" />
      </svg>

      {/* HUD overlays */}
      <div className="pointer-events-none absolute left-4 top-3 text-[10px] uppercase tracking-[0.2em] text-slate-500">
        <div className="font-semibold text-cyan-300/80">Tactical grid // Dubai</div>
        <div>
          {tick !== undefined ? `tick ${tick}` : "tick -"} · {simTime ? `${simTime.slice(11, 16)} GST` : "--:--"}
        </div>
        {actuating && (
          <div className="mt-1 text-emerald-300">
            Actuation {actuating.step}/{actuating.total}
          </div>
        )}
      </div>
      <div className="pointer-events-none absolute bottom-3 left-4 flex items-center gap-4 text-[10px] uppercase tracking-widest text-slate-400">
        {[
          ["#EF4444", "Red · critical"],
          ["#F59E0B", "Amber · stressed"],
          ["#10B981", "Green · nominal"],
        ].map(([c, l]) => (
          <span key={l} className="flex items-center gap-1.5">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: c, boxShadow: `0 0 8px ${c}` }} />
            {l}
          </span>
        ))}
      </div>
      {zones.length === 0 && (
        <div className="absolute inset-0 flex items-center justify-center text-xs uppercase tracking-[0.3em] text-slate-500">
          Awaiting telemetry…
        </div>
      )}
    </div>
  );
}
