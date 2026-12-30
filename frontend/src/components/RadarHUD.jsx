import { useEffect, useMemo, useRef } from 'react';
import { VALID_MODES } from '../hooks/useEchoBeacon.js';

const MODE_LABELS = {
  LIVE_AUDIO: 'LIVE AUDIO',
  SIM_FPGA: 'SIM FPGA',
  REPLAY_LOG: 'REPLAY LOG',
};

const TREND_CONFIG = {
  CLOSER: {
    label: 'CLOSER',
    color: 'text-eb-verified border-eb-verified/40 bg-eb-verified/10',
    icon: '↓',
  },
  FARTHER: {
    label: 'FARTHER',
    color: 'text-eb-amber border-eb-amber/40 bg-eb-amber/10',
    icon: '↑',
  },
  STABLE: {
    label: 'STABLE',
    color: 'text-eb-text border-eb-border bg-eb-elevated',
    icon: '→',
  },
  UNKNOWN: {
    label: 'UNKNOWN',
    color: 'text-eb-muted border-eb-border bg-eb-bgAlt',
    icon: '—',
  },
};

const DEFAULT_RANGE_M = 20;

/**
 * Picks a clean instrument range scale (meters) that keeps valid targets
 * comfortably inside the outer ring.
 */
function selectRangeScale(distanceM) {
  if (distanceM === null || distanceM <= 0) return DEFAULT_RANGE_M;
  const steps = [10, 20, 25, 40, 50, 75, 100];
  for (const step of steps) {
    if (distanceM <= step * 0.92) return step;
  }
  return Math.ceil(distanceM / 25) * 25;
}

/**
 * Normalizes bearing into [0, 360). Preserves 0 degrees as valid.
 */
function normalizeBearing(deg) {
  if (deg === null) return null;
  const normalized = ((deg % 360) + 360) % 360;
  return normalized >= 360 ? 0 : normalized;
}

/**
 * Polar-to-Cartesian conversion matching backend/app/hardware/bearing.py:
 *   bearing_deg = atan2(u_y, u_x) in [0, 360)
 *   0 deg = +X (right / East), 90 deg = +Y (up / North), counter-clockwise positive.
 * Canvas Y increases downward, so we negate sin(theta).
 */
function polarToCanvas(cx, cy, radiusPx, bearingDeg) {
  const rad = (bearingDeg * Math.PI) / 180;
  return {
    x: cx + radiusPx * Math.cos(rad),
    y: cy - radiusPx * Math.sin(rad),
  };
}

function formatNumber(value, decimals = 1) {
  if (value === null) return '—';
  return value.toFixed(decimals);
}

function CorrelationChart({ peaks }) {
  const width = 320;
  const height = 96;
  const padX = 12;
  const padTop = 10;
  const padBottom = 18;
  const plotW = width - padX * 2;
  const plotH = height - padTop - padBottom;
  const baselineY = padTop + plotH;

  const hasPeaks = Array.isArray(peaks) && peaks.length > 0;
  const maxVal = useMemo(() => {
    if (!hasPeaks) return 1;
    const peakMax = Math.max(...peaks.map((v) => Math.abs(v)), 0.001);
    return peakMax <= 1 ? 1 : peakMax;
  }, [hasPeaks, peaks]);

  return (
    <div className="eb-panel-alt p-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="eb-label">Correlation Profile</span>
        <span className="font-mono text-[11px] text-eb-textSec tabular-nums">
          {hasPeaks ? `${peaks.length} ${peaks.length === 1 ? 'PEAK' : 'PEAKS'}` : 'NO DATA'}
        </span>
      </div>

      {!hasPeaks ? (
        <div className="flex h-[96px] flex-col items-center justify-center border border-dashed border-eb-border/80 bg-eb-bg/60 px-3 text-center">
          <span className="font-mono text-[11px] tracking-wider text-eb-muted">
            AWAITING SIGNAL DATA
          </span>
        </div>
      ) : (
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="h-[96px] w-full overflow-visible bg-eb-bg/70"
          role="img"
          aria-label={`Correlation peaks chart showing ${peaks.length} peaks`}
        >
          {/* Subtle horizontal grid */}
          {[0.25, 0.5, 0.75, 1].map((frac) => {
            const y = baselineY - frac * plotH;
            return (
              <line
                key={frac}
                x1={padX}
                y1={y}
                x2={width - padX}
                y2={y}
                stroke="#29332D"
                strokeWidth="0.75"
                strokeDasharray={frac === 1 ? 'none' : '2 3'}
              />
            );
          })}

          {/* Baseline */}
          <line
            x1={padX}
            y1={baselineY}
            x2={width - padX}
            y2={baselineY}
            stroke="#59675F"
            strokeWidth="1"
          />

          {/* Individual correlation spikes */}
          {peaks.map((val, idx) => {
            const count = peaks.length;
            const x =
              count === 1
                ? padX + plotW / 2
                : padX + (idx / (count - 1)) * (plotW - 24) + 12;
            const clamped = Math.max(0, Math.min(1, Math.abs(val) / maxVal));
            const y = baselineY - clamped * plotH;
            const isPrimary = Math.abs(val) === Math.max(...peaks.map((p) => Math.abs(p)));

            return (
              <g key={`${idx}-${val}`}>
                <line
                  x1={x}
                  y1={baselineY}
                  x2={x}
                  y2={y}
                  stroke={isPrimary ? '#B8F36B' : '#70D69B'}
                  strokeWidth={isPrimary ? 2.5 : 1.75}
                  className="transition-all duration-150"
                />
                <circle
                  cx={x}
                  cy={y}
                  r={isPrimary ? 3 : 2}
                  fill={isPrimary ? '#B8F36B' : '#70D69B'}
                  className="transition-all duration-150"
                />
                <text
                  x={x}
                  y={height - 4}
                  textAnchor="middle"
                  fill="#929E96"
                  fontSize="9"
                  fontFamily="IBM Plex Mono, monospace"
                >
                  {val.toFixed(2)}
                </text>
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}

export default function RadarHUD({
  connectionState,
  isStale,
  telemetry,
  confirmedMode,
  modePending,
  modeError,
  onSwitchMode,
  lastFrameAt,
}) {
  const containerRef = useRef(null);
  const canvasRef = useRef(null);
  const sweepAngleRef = useRef(90); // degrees, counter-clockwise from +X
  const latestDataRef = useRef({
    distanceM: null,
    bearingDeg: null,
    verified: false,
    isStale: false,
    connectionState: 'DISCONNECTED',
  });

  const distanceM = telemetry?.distance_m ?? null;
  const bearingDeg = normalizeBearing(telemetry?.bearing_deg ?? null);
  const snrDb = telemetry?.snr_db ?? null;
  const trend = telemetry?.trend ?? 'UNKNOWN';
  const verified = telemetry?.hmac_sha3_verified === true;
  const corrPeaks = telemetry?.corr_peaks ?? [];
  const hasDistance =
    typeof distanceM === 'number' && Number.isFinite(distanceM) && distanceM >= 0;
  const hasLock = hasDistance && bearingDeg !== null;
  const isRangeOnly = hasDistance && bearingDeg === null;
  const rangeScaleM = selectRangeScale(distanceM);
  const trendMeta = TREND_CONFIG[trend] || TREND_CONFIG.UNKNOWN;

  // Keep canvas draw loop synchronized without restarting rAF on every telemetry packet.
  latestDataRef.current = {
    distanceM,
    bearingDeg,
    verified,
    isStale,
    connectionState,
    hasLock,
    isRangeOnly,
    rangeScaleM,
  };

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const prefersReducedMotion =
      typeof window !== 'undefined' &&
      window.matchMedia &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let size = 400;
    let dpr = Math.min(window.devicePixelRatio || 1, 2);
    let rafId = null;
    let lastTs = performance.now();

    const resize = () => {
      const rect = container.getBoundingClientRect();
      const side = Math.max(240, Math.floor(Math.min(rect.width, rect.height)));
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      size = side;
      canvas.width = side * dpr;
      canvas.height = side * dpr;
      canvas.style.width = `${side}px`;
      canvas.style.height = `${side}px`;
    };

    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(container);

    const draw = (ts) => {
      const dt = Math.min(0.1, (ts - lastTs) / 1000);
      lastTs = ts;

      const data = latestDataRef.current;
      const isLive = data.connectionState === 'CONNECTED' && !data.isStale;

      if (!prefersReducedMotion) {
        // Counter-clockwise sweep consistent with backend bearing convention (42 deg/s).
        sweepAngleRef.current = (sweepAngleRef.current + dt * 42) % 360;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, size, size);

      const cx = size / 2;
      const cy = size / 2;
      const outerPad = Math.max(34, size * 0.085);
      const radius = Math.max(60, size / 2 - outerPad);

      // Instrument background disk
      ctx.fillStyle = '#0C100E';
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.fill();

      // Subtle concentric range rings (4 divisions)
      const ringCount = 4;
      for (let i = 1; i <= ringCount; i += 1) {
        const r = (radius / ringCount) * i;
        ctx.strokeStyle = i === ringCount ? '#39473F' : '#1E2722';
        ctx.lineWidth = i === ringCount ? 1.5 : 1;
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.stroke();

        // Range label along the 90 deg (+Y) axis
        const labelVal = (data.rangeScaleM / ringCount) * i;
        ctx.fillStyle = '#59675F';
        ctx.font = '500 10px "IBM Plex Mono", ui-monospace, monospace';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'bottom';
        ctx.fillText(`${Math.round(labelVal)}m`, cx + 5, cy - r + 11);
      }

      // Crosshairs (0/180 and 90/270 axes)
      ctx.strokeStyle = '#1E2722';
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx - radius, cy);
      ctx.lineTo(cx + radius, cy);
      ctx.moveTo(cx, cy - radius);
      ctx.lineTo(cx, cy + radius);
      ctx.stroke();

      // Diagonal intercardinal reference lines
      ctx.save();
      ctx.setLineDash([3, 5]);
      ctx.strokeStyle = '#19211D';
      for (const deg of [45, 135]) {
        const p1 = polarToCanvas(cx, cy, radius, deg);
        const p2 = polarToCanvas(cx, cy, radius, deg + 180);
        ctx.beginPath();
        ctx.moveTo(p1.x, p1.y);
        ctx.lineTo(p2.x, p2.y);
        ctx.stroke();
      }
      ctx.restore();

      // Outer degree ticks (every 10 deg, major every 30 deg / 90 deg)
      for (let deg = 0; deg < 360; deg += 10) {
        const isCardinal = deg % 90 === 0;
        const isMajor = deg % 30 === 0;
        const tickLen = isCardinal ? 10 : isMajor ? 7 : 4;
        const inner = polarToCanvas(cx, cy, radius - tickLen, deg);
        const outer = polarToCanvas(cx, cy, radius, deg);

        ctx.strokeStyle = isCardinal ? '#59675F' : isMajor ? '#39473F' : '#26302B';
        ctx.lineWidth = isCardinal ? 1.5 : 1;
        ctx.beginPath();
        ctx.moveTo(inner.x, inner.y);
        ctx.lineTo(outer.x, outer.y);
        ctx.stroke();
      }

      // Degree labels around perimeter (0° = +X/E, 90° = +Y/N, CCW positive)
      const labelAngles = [
        { deg: 0, text: '0° / E' },
        { deg: 45, text: '45°' },
        { deg: 90, text: '90° / N' },
        { deg: 135, text: '135°' },
        { deg: 180, text: '180° / W' },
        { deg: 225, text: '225°' },
        { deg: 270, text: '270° / S' },
        { deg: 315, text: '315°' },
      ];
      ctx.fillStyle = '#929E96';
      ctx.font = '500 10px "IBM Plex Mono", ui-monospace, monospace';
      for (const { deg, text } of labelAngles) {
        const pt = polarToCanvas(cx, cy, radius + 16, deg);
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        ctx.fillText(text, pt.x, pt.y);
      }

      // Rotating sweep wedge (subtle layered persistence, no neon glow)
      if (!prefersReducedMotion) {
        const sweepDeg = sweepAngleRef.current;
        const segments = 22;
        const trailArcDeg = 46;
        const sweepColor = isLive ? '184, 243, 107' : '146, 158, 150';

        for (let i = 0; i < segments; i += 1) {
          const aStart = sweepDeg - (i + 1) * (trailArcDeg / segments);
          const aEnd = sweepDeg - i * (trailArcDeg / segments);
          const alpha = (1 - i / segments) * (isLive ? 0.14 : 0.06);

          ctx.fillStyle = `rgba(${sweepColor}, ${alpha.toFixed(4)})`;
          ctx.beginPath();
          ctx.moveTo(cx, cy);
          // Canvas arc uses clockwise positive radians; negate degrees for CCW math convention
          ctx.arc(cx, cy, radius - 1, -(aEnd * Math.PI) / 180, -(aStart * Math.PI) / 180);
          ctx.closePath();
          ctx.fill();
        }

        // Leading sweep line
        const leadPt = polarToCanvas(cx, cy, radius - 1, sweepDeg);
        ctx.strokeStyle = isLive ? 'rgba(184, 243, 107, 0.72)' : 'rgba(146, 158, 150, 0.4)';
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(leadPt.x, leadPt.y);
        ctx.stroke();
      }

      // Directional FPGA bearing ray & perimeter arrow (only when bearing is valid)
      if (data.bearingDeg !== null) {
        const bearingColor = data.verified ? '#70D69B' : '#E9B45C';
        const rayEnd = polarToCanvas(cx, cy, radius - 2, data.bearingDeg);

        ctx.save();
        ctx.setLineDash([4, 4]);
        ctx.strokeStyle = data.isStale ? 'rgba(146, 158, 150, 0.45)' : bearingColor;
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.moveTo(cx, cy);
        ctx.lineTo(rayEnd.x, rayEnd.y);
        ctx.stroke();
        ctx.restore();

        // Perimeter directional triangle pointing along the bearing
        const tip = polarToCanvas(cx, cy, radius - 1, data.bearingDeg);
        const baseLeft = polarToCanvas(cx, cy, radius - 11, data.bearingDeg + 2.4);
        const baseRight = polarToCanvas(cx, cy, radius - 11, data.bearingDeg - 2.4);
        ctx.fillStyle = data.isStale ? '#929E96' : bearingColor;
        ctx.beginPath();
        ctx.moveTo(tip.x, tip.y);
        ctx.lineTo(baseLeft.x, baseLeft.y);
        ctx.lineTo(baseRight.x, baseRight.y);
        ctx.closePath();
        ctx.fill();
      }

      // Victim echo marker (full lock at bearing, or range-only fallback along 0° axis)
      if (data.hasLock || data.isRangeOnly) {
        const clampedRatio = Math.min(1, data.distanceM / data.rangeScaleM);
        const targetRadiusPx = clampedRatio * radius;
        const targetBearingDeg = data.hasLock ? data.bearingDeg : 0;
        const targetPt = polarToCanvas(cx, cy, targetRadiusPx, targetBearingDeg);
        const targetColor = data.isStale
          ? '#929E96'
          : data.verified
          ? '#B8F36B'
          : '#E9B45C';

        // Subtle dashed range ring in 1-mic range-only mode (bearing unavailable)
        if (data.isRangeOnly && targetRadiusPx > 0) {
          ctx.save();
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = data.isStale
            ? 'rgba(146, 158, 150, 0.35)'
            : data.verified
            ? 'rgba(184, 243, 107, 0.40)'
            : 'rgba(233, 180, 92, 0.40)';
          ctx.lineWidth = 1.1;
          ctx.beginPath();
          ctx.arc(cx, cy, targetRadiusPx, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }

        // Subtle pulse ring when live and motion permitted
        if (!prefersReducedMotion && isLive) {
          const phase = (ts % 1800) / 1800;
          const pulseRadius = 7 + phase * 14;
          const pulseAlpha = (1 - phase) * 0.55;
          ctx.strokeStyle = data.verified
            ? `rgba(184, 243, 107, ${pulseAlpha.toFixed(3)})`
            : `rgba(233, 180, 92, ${pulseAlpha.toFixed(3)})`;
          ctx.lineWidth = 1.25;
          ctx.beginPath();
          ctx.arc(targetPt.x, targetPt.y, pulseRadius, 0, Math.PI * 2);
          ctx.stroke();
        }

        // Precision target reticle
        ctx.strokeStyle = targetColor;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(targetPt.x, targetPt.y, 7, 0, Math.PI * 2);
        ctx.stroke();

        ctx.fillStyle = targetColor;
        ctx.beginPath();
        ctx.arc(targetPt.x, targetPt.y, 3, 0, Math.PI * 2);
        ctx.fill();

        // Compact target readout next to marker
        const label = `${data.distanceM.toFixed(1)}m`;
        const lx = targetPt.x + (targetPt.x > cx + radius * 0.45 ? -44 : 11);
        const ly = targetPt.y + (targetPt.y < cy - radius * 0.6 ? 12 : -8);
        ctx.fillStyle = '#090C0B';
        ctx.fillRect(lx - 2, ly - 9, 38, 13);
        ctx.fillStyle = targetColor;
        ctx.font = '600 10px "IBM Plex Mono", ui-monospace, monospace';
        ctx.textAlign = 'left';
        ctx.textBaseline = 'middle';
        ctx.fillText(label, lx, ly - 2);
      }

      // Central RECEIVER origin marker
      ctx.fillStyle = '#151C19';
      ctx.strokeStyle = '#E8EEE9';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.arc(cx, cy, 4.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = '#E8EEE9';
      ctx.beginPath();
      ctx.arc(cx, cy, 1.5, 0, Math.PI * 2);
      ctx.fill();

      rafId = requestAnimationFrame(draw);
    };

    rafId = requestAnimationFrame(draw);

    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      observer.disconnect();
    };
  }, []);

  const lastUpdateLabel = lastFrameAt
    ? new Date(lastFrameAt).toLocaleTimeString([], {
        hour12: false,
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
      })
    : '—';

  return (
    <div className="eb-view-enter grid min-h-[calc(100vh-56px)] grid-cols-1 gap-4 p-4 lg:grid-cols-[minmax(0,1fr)_360px] xl:grid-cols-[minmax(0,1fr)_390px]">
      {/* PRIMARY RADAR INSTRUMENT */}
      <section className="eb-panel flex min-h-[420px] flex-col justify-between">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-eb-border px-4 py-2.5">
          <div className="flex items-center gap-3">
            <span className="eb-label text-eb-text">Acoustic Localization Scope</span>
            <span className="hidden h-3 w-px bg-eb-border sm:inline-block" />
            <span className="font-mono text-[11px] text-eb-textSec">
              SCALE 0–{rangeScaleM} m
            </span>
          </div>

          <div className="flex items-center gap-3 font-mono text-[11px]">
            <span className="text-eb-muted">
              FRAME <span className="text-eb-textSec tabular-nums">{lastUpdateLabel}</span>
            </span>
            {hasLock ? (
              <span className="border border-eb-verified/40 bg-eb-verified/10 px-2 py-0.5 text-eb-verified">
                TARGET LOCK
              </span>
            ) : isRangeOnly ? (
              <span className="border border-eb-amber/40 bg-eb-amber/10 px-2 py-0.5 text-eb-amber">
                RANGE ONLY
              </span>
            ) : (
              <span className="border border-eb-border bg-eb-bgAlt px-2 py-0.5 text-eb-muted">
                NO LOCK
              </span>
            )}
          </div>
        </div>

        {/* Canvas container */}
        <div className="relative flex flex-1 items-center justify-center bg-eb-bg/40 p-3">
          <div
            ref={containerRef}
            className="relative flex h-full max-h-[620px] w-full max-w-[620px] min-h-[300px] items-center justify-center"
          >
            <canvas
              ref={canvasRef}
              className="block"
              aria-label="EchoBeacon acoustic localization radar display"
            />

            {/* Honest unavailable state overlay */}
            {!hasLock && (
              <div className="pointer-events-none absolute bottom-4 left-1/2 -translate-x-1/2 border border-eb-border bg-eb-bg/90 px-3 py-1.5 text-center">
                <span className="font-mono text-[11px] font-medium tracking-wider text-eb-textSec">
                  {!hasDistance && bearingDeg === null
                    ? 'NO LOCK — AWAITING DISTANCE & BEARING'
                    : !hasDistance
                    ? 'NO LOCK — DISTANCE UNAVAILABLE'
                    : 'BEARING N/A (1-MIC MODE)'}
                </span>
              </div>
            )}
          </div>
        </div>

        {/* Instrument legend bar */}
        <div className="grid grid-cols-2 gap-x-4 gap-y-2 border-t border-eb-border bg-eb-bgAlt px-4 py-2.5 text-[11px] sm:grid-cols-4">
          <div className="flex items-center gap-2">
            <span className="h-2 w-2 rounded-full border border-eb-text bg-eb-panel" />
            <span className="font-mono text-eb-textSec">RECEIVER</span>
          </div>
          <div className="flex items-center gap-2">
            <span
              className={`h-2 w-2 rounded-full ${
                hasLock || isRangeOnly
                  ? verified
                    ? 'bg-eb-signal'
                    : 'bg-eb-amber'
                  : 'bg-eb-muted'
              }`}
            />
            <span className="font-mono text-eb-textSec">TARGET</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="h-0.5 w-3 bg-eb-signal/70" />
            <span className="font-mono text-eb-textSec">SIGNAL SWEEP</span>
          </div>
          <div className="flex items-center justify-end gap-2 sm:justify-start">
            <span className="font-mono text-eb-muted">0°=+X · 90°=+Y · CCW</span>
          </div>
        </div>
      </section>

      {/* TELEMETRY SIDEBAR */}
      <aside className="flex flex-col gap-3">
        {/* Connection / Staleness warning */}
        {(connectionState !== 'CONNECTED' || isStale) && (
          <div
            role="status"
            aria-live="polite"
            className={`border px-3 py-2 text-xs ${
              isStale
                ? 'border-eb-amber/50 bg-eb-amber/10 text-eb-amber'
                : 'border-eb-red/40 bg-eb-red/10 text-eb-red'
            }`}
          >
            <div className="font-mono text-[11px] font-semibold tracking-wider">
              {isStale
                ? 'TELEMETRY STALE (> 1.5 s)'
                : connectionState === 'RECONNECTING'
                ? 'LINK INTERRUPTED — RECONNECTING'
                : 'LINK DISCONNECTED'}
            </div>
            <div className="mt-0.5 text-[11px] text-eb-textSec">
              {isStale
                ? 'Showing last received values. Do not treat as current.'
                : 'Waiting for WebSocket stream on ws://localhost:8000/ws.'}
            </div>
          </div>
        )}

        {/* Primary Telemetry Instrument Block */}
        <div className="eb-panel divide-y divide-eb-border">
          {/* A. Distance */}
          <div className="p-4">
            <div className="flex items-center justify-between">
              <span className="eb-label">Distance to Target</span>
              {distanceM === null && (
                <span className="font-mono text-[10px] tracking-wider text-eb-muted">
                  NO LOCK
                </span>
              )}
            </div>
            <div className="mt-1.5 flex items-baseline gap-2">
              <span className="font-mono text-4xl font-semibold tracking-tight text-eb-text tabular-nums">
                {formatNumber(distanceM, 2)}
              </span>
              <span className="font-mono text-sm text-eb-textSec">m</span>
            </div>
          </div>

          {/* B. Bearing + Trend */}
          <div className="grid grid-cols-2 divide-x divide-eb-border">
            <div className="p-3.5">
              <span className="eb-label">FPGA Direction</span>
              <div className="mt-1.5 flex items-center gap-2">
                {bearingDeg !== null ? (
                  <svg
                    width="16"
                    height="16"
                    viewBox="0 0 24 24"
                    className="shrink-0 text-eb-signal transition-transform duration-150"
                    style={{ transform: `rotate(${-bearingDeg}deg)` }}
                    aria-hidden="true"
                  >
                    <path
                      d="M3 12h15m0 0-5-5m5 5-5 5"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="square"
                    />
                  </svg>
                ) : (
                  <span className="font-mono text-sm text-eb-muted">—</span>
                )}
                <span className="font-mono text-xl font-medium text-eb-text tabular-nums">
                  {bearingDeg !== null ? `${bearingDeg.toFixed(1)}°` : 'N/A'}
                </span>
              </div>
              <div className="mt-0.5 font-mono text-[10px] text-eb-muted">
                {bearingDeg !== null ? 'BEARING (0° = +X)' : 'BEARING N/A (1-MIC MODE)'}
              </div>
            </div>

            <div className="p-3.5">
              <span className="eb-label">Range Trend</span>
              <div className="mt-2">
                <span
                  className={`inline-flex items-center gap-1.5 border px-2 py-0.5 font-mono text-xs font-medium ${trendMeta.color}`}
                >
                  <span aria-hidden="true">{trendMeta.icon}</span>
                  <span>{trendMeta.label}</span>
                </span>
              </div>
              <div className="mt-1.5 font-mono text-[10px] text-eb-muted">
                BACKEND REPORTED
              </div>
            </div>
          </div>

          {/* C. Signal Quality / SNR */}
          <div className="flex items-center justify-between p-3.5">
            <div>
              <span className="eb-label">Signal Quality / SNR</span>
              <div className="mt-0.5 font-mono text-[10px] text-eb-muted">
                BANDPASS 2–6 kHz
              </div>
            </div>
            <div className="font-mono text-2xl font-medium text-eb-text tabular-nums">
              {formatNumber(snrDb, 1)}
              <span className="ml-1 text-xs text-eb-textSec">dB</span>
            </div>
          </div>
        </div>

        {/* D. Correlation Profile */}
        <CorrelationChart peaks={corrPeaks} />

        {/* E. Cryptographic Verification (STRICTLY gated by hmac_sha3_verified === true) */}
        <div
          className={`border p-3.5 ${
            verified
              ? 'border-eb-verified/40 bg-eb-verified/10'
              : 'border-eb-amber/40 bg-eb-amber/10'
          }`}
          role="status"
          aria-live="polite"
        >
          <div className="flex items-start gap-2.5">
            <span
              className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center border font-mono text-xs font-semibold ${
                verified
                  ? 'border-eb-verified text-eb-verified'
                  : 'border-eb-amber text-eb-amber'
              }`}
              aria-hidden="true"
            >
              {verified ? '✓' : '!'}
            </span>
            <div className="min-w-0">
              <div
                className={`font-mono text-[11px] font-semibold tracking-wider ${
                  verified ? 'text-eb-verified' : 'text-eb-amber'
                }`}
              >
                {verified
                  ? 'SHA-3 VERIFIED'
                  : 'CRYPTOGRAPHIC VERIFICATION NOT CONFIRMED'}
              </div>
              <div className="mt-1 text-[11px] text-eb-textSec">
                {verified
                  ? 'HMAC-SHA3-256 packet tag validated on current frame.'
                  : 'Treat distance and bearing as unverified until HMAC-SHA3 tag passes.'}
              </div>
            </div>
          </div>
        </div>

        {/* F. Operating Mode Selector */}
        <div className="eb-panel p-3.5">
          <div className="mb-2 flex items-center justify-between">
            <span className="eb-label">Operating Mode</span>
            {modePending && (
              <span className="font-mono text-[10px] tracking-wider text-eb-amber">
                SWITCHING…
              </span>
            )}
          </div>

          <div
            className="grid grid-cols-3 gap-1"
            role="group"
            aria-label="Select EchoBeacon operating mode"
          >
            {VALID_MODES.map((mode) => {
              const active = confirmedMode === mode;
              return (
                <button
                  key={mode}
                  type="button"
                  disabled={modePending}
                  onClick={() => onSwitchMode(mode)}
                  aria-pressed={active}
                  className={`border px-2 py-2 font-mono text-[10px] font-medium tracking-wider transition-colors disabled:cursor-not-allowed disabled:opacity-60 ${
                    active
                      ? 'border-eb-signal bg-eb-signal/15 text-eb-signal'
                      : 'border-eb-border bg-eb-bgAlt text-eb-textSec hover:border-eb-muted hover:text-eb-text'
                  }`}
                >
                  {MODE_LABELS[mode]}
                </button>
              );
            })}
          </div>

          {modeError && (
            <div
              role="alert"
              className="mt-2 border border-eb-red/40 bg-eb-red/10 px-2.5 py-1.5 font-mono text-[10px] text-eb-red"
            >
              MODE ERROR: {modeError}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
