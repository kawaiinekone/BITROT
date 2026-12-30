import { useState } from 'react';
import RadarHUD from './components/RadarHUD.jsx';
import VictimSOS from './components/VictimSOS.jsx';
import { useEchoBeacon } from './hooks/useEchoBeacon.js';

const CONNECTION_META = {
  CONNECTED: {
    label: 'LIVE',
    dotClass: 'bg-eb-signal',
    textClass: 'text-eb-signal border-eb-signal/40 bg-eb-signal/10',
  },
  STALE: {
    label: 'STALE',
    dotClass: 'bg-eb-amber',
    textClass: 'text-eb-amber border-eb-amber/40 bg-eb-amber/10',
  },
  RECONNECTING: {
    label: 'RECONNECTING',
    dotClass: 'bg-eb-amber',
    textClass: 'text-eb-amber border-eb-amber/40 bg-eb-amber/10',
  },
  DISCONNECTED: {
    label: 'DISCONNECTED',
    dotClass: 'bg-eb-red',
    textClass: 'text-eb-red border-eb-red/40 bg-eb-red/10',
  },
};

export default function App() {
  const [activeView, setActiveView] = useState('RADAR'); // 'RADAR' | 'SOS'
  const {
    connectionState,
    isStale,
    telemetry,
    lastFrameAt,
    confirmedMode,
    modePending,
    modeError,
    switchMode,
    sosState,
    setSosActive,
  } = useEchoBeacon();

  const connMeta = CONNECTION_META[connectionState] || CONNECTION_META.DISCONNECTED;
  const victimId = telemetry?.victim_id ?? null;
  const sha3Verified = telemetry?.hmac_sha3_verified === true;
  const modeDisplay = confirmedMode ?? telemetry?.mode ?? '—';

  return (
    <div className="min-h-screen bg-eb-bg text-eb-text">
      {/* Persistent Operational Header */}
      <header className="sticky top-0 z-30 border-b border-eb-border bg-eb-bgAlt">
        <div className="flex min-h-[56px] flex-wrap items-center justify-between gap-3 px-4 py-2">
          {/* Left: Product identity */}
          <div className="flex items-center gap-3">
            <div
              className="flex h-8 w-8 shrink-0 items-center justify-center border border-eb-border bg-eb-panel"
              aria-hidden="true"
            >
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
                <circle cx="12" cy="12" r="9" stroke="#59675F" strokeWidth="1.25" />
                <circle cx="12" cy="12" r="4.5" stroke="#B8F36B" strokeWidth="1.25" />
                <circle cx="12" cy="12" r="1.5" fill="#B8F36B" />
                <line x1="12" y1="12" x2="18.5" y2="5.5" stroke="#B8F36B" strokeWidth="1.25" />
              </svg>
            </div>
            <div className="leading-tight">
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold tracking-tight text-eb-text">
                  EchoBeacon
                </span>
                <span className="hidden border border-eb-border bg-eb-panel px-1.5 py-0.5 font-mono text-[9px] tracking-wider text-eb-muted sm:inline-block">
                  EB / FIELD UNIT
                </span>
              </div>
              <div className="font-mono text-[9px] tracking-[0.12em] text-eb-textSec">
                ACOUSTIC SEARCH &amp; RESCUE SYSTEM
              </div>
            </div>
          </div>

          {/* Center: Mode + WebSocket Connection Status */}
          <div className="flex items-center gap-2 font-mono text-[11px]">
            <div className="border border-eb-border bg-eb-panel px-2.5 py-1 text-eb-textSec">
              MODE <span className="text-eb-text">{modeDisplay}</span>
            </div>

            <div
              className={`inline-flex items-center gap-1.5 border px-2.5 py-1 font-medium tracking-wider ${connMeta.textClass}`}
              role="status"
              aria-live="polite"
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${connMeta.dotClass} ${
                  connectionState === 'CONNECTED' ? 'eb-pulse-dot' : ''
                }`}
                aria-hidden="true"
              />
              <span>{connMeta.label}</span>
            </div>
          </div>

          {/* Right: Victim ID + SHA-3 badge + View Switcher */}
          <div className="flex flex-wrap items-center gap-2">
            <div className="hidden items-center gap-2 font-mono text-[11px] xl:flex">
              <span className="border border-eb-border bg-eb-panel px-2.5 py-1 text-eb-textSec">
                ID <span className="text-eb-text">{victimId ?? '—'}</span>
              </span>
              <span
                className={`border px-2.5 py-1 font-medium tracking-wider ${
                  sha3Verified
                    ? 'border-eb-verified/40 bg-eb-verified/10 text-eb-verified'
                    : 'border-eb-amber/40 bg-eb-amber/10 text-eb-amber'
                }`}
              >
                {sha3Verified ? 'SHA-3 VERIFIED' : 'UNVERIFIED'}
              </span>
            </div>

            {/* Two-tab navigation */}
            <nav
              className="flex items-center border border-eb-border bg-eb-panel p-0.5"
              aria-label="Primary views"
            >
              <button
                type="button"
                onClick={() => setActiveView('RADAR')}
                aria-current={activeView === 'RADAR' ? 'page' : undefined}
                className={`px-3 py-1 font-mono text-[10px] font-medium tracking-wider transition-colors ${
                  activeView === 'RADAR'
                    ? 'bg-eb-elevated text-eb-signal border-b border-eb-signal'
                    : 'text-eb-textSec hover:text-eb-text'
                }`}
              >
                RESCUER RADAR HUD
              </button>
              <button
                type="button"
                onClick={() => setActiveView('SOS')}
                aria-current={activeView === 'SOS' ? 'page' : undefined}
                className={`px-3 py-1 font-mono text-[10px] font-medium tracking-wider transition-colors ${
                  activeView === 'SOS'
                    ? 'bg-eb-elevated text-eb-red border-b border-eb-red'
                    : 'text-eb-textSec hover:text-eb-text'
                }`}
              >
                VICTIM SOS
              </button>
            </nav>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main>
        {activeView === 'RADAR' ? (
          <RadarHUD
            connectionState={connectionState}
            isStale={isStale}
            telemetry={telemetry}
            confirmedMode={confirmedMode}
            modePending={modePending}
            modeError={modeError}
            onSwitchMode={switchMode}
            lastFrameAt={lastFrameAt}
          />
        ) : (
          <VictimSOS
            connectionState={connectionState}
            sosState={sosState}
            onSetSosActive={setSosActive}
          />
        )}
      </main>
    </div>
  );
}
