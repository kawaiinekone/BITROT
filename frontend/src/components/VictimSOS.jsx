import { useState } from 'react';

function getSosStatusMeta(sosState) {
  if (sosState.pending) {
    return {
      label:
        sosState.pendingAction === 'ACTIVATING'
          ? 'TRANSMITTING SOS ACTIVATION…'
          : 'TRANSMITTING SOS DEACTIVATION…',
      badgeClass: 'border-eb-amber/50 bg-eb-amber/10 text-eb-amber',
      detail: 'Waiting for confirmation from http://localhost:5000/sos.',
    };
  }

  if (sosState.active && sosState.serverConfirmed === true) {
    return {
      label: 'SOS ACTIVE — SERVER CONFIRMED',
      badgeClass: 'border-eb-red/60 bg-eb-red/15 text-eb-red',
      detail: sosState.responderState
        ? `Victim responder confirmed active (state: ${sosState.responderState}).`
        : 'Backend confirmed victim responder is active.',
    };
  }

  if (sosState.active && sosState.serverConfirmed === false) {
    return {
      label: 'SOS ACTIVE — LOCAL ONLY',
      badgeClass: 'border-eb-amber/60 bg-eb-amber/15 text-eb-amber',
      detail:
        'Request could not be confirmed by the server. Rescuers have NOT been notified over the network.',
    };
  }

  if (!sosState.active && sosState.serverConfirmed === true) {
    return {
      label: 'SOS INACTIVE — SERVER CONFIRMED',
      badgeClass: 'border-eb-verified/40 bg-eb-verified/10 text-eb-verified',
      detail: sosState.responderState
        ? `Backend confirmed responder stopped (state: ${sosState.responderState}).`
        : 'Backend confirmed SOS responder is inactive.',
    };
  }

  if (!sosState.active && sosState.serverConfirmed === false) {
    return {
      label: 'SOS INACTIVE — LOCAL ONLY',
      badgeClass: 'border-eb-amber/50 bg-eb-amber/10 text-eb-amber',
      detail:
        'Deactivation request failed to reach the server. Local UI is inactive only.',
    };
  }

  return {
    label: 'READY — SOS INACTIVE',
    badgeClass: 'border-eb-border bg-eb-elevated text-eb-textSec',
    detail: 'Press the SOS control below to transmit an activation request.',
  };
}

export default function VictimSOS({ connectionState, sosState, onSetSosActive }) {
  const [visualStandby, setVisualStandby] = useState(false);
  const statusMeta = getSosStatusMeta(sosState);

  // Pure-black frontend visual standby mode (no claim of OLED hardware sleep/power control).
  if (visualStandby) {
    return (
      <div
        className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-[#000000] px-6 text-center select-none"
        role="region"
        aria-label="UI Visual Standby Mode"
      >
        <div className="max-w-sm space-y-6">
          <div className="font-mono text-[11px] tracking-[0.2em] text-[#59675F]">
            UI VISUAL STANDBY
          </div>

          <div
            className={`inline-block border px-3 py-1.5 font-mono text-xs ${
              sosState.active
                ? 'border-[#5c2b29] text-[#a65250]'
                : 'border-[#222925] text-[#59675F]'
            }`}
          >
            {sosState.active
              ? sosState.serverConfirmed === true
                ? 'SOS ACTIVE — SERVER CONFIRMED'
                : 'SOS ACTIVE — LOCAL ONLY'
              : 'SOS INACTIVE'}
          </div>

          <p className="text-xs leading-relaxed text-[#46514B]">
            Frontend visual black screen only. This mode does not control device display
            hardware or power management.
          </p>

          <button
            type="button"
            onClick={() => setVisualStandby(false)}
            className="border border-[#29332D] bg-[#0B0E0D] px-6 py-3 font-mono text-xs tracking-wider text-[#929E96] transition-colors hover:border-[#59675F] hover:text-[#E8EEE9]"
          >
            EXIT UI VISUAL STANDBY
          </button>
        </div>
      </div>
    );
  }

  const handleToggle = () => {
    if (sosState.pending) return;
    onSetSosActive(!sosState.active);
  };

  return (
    <div className="eb-view-enter flex min-h-[calc(100vh-56px)] flex-col items-center justify-center px-4 py-8">
      <div className="w-full max-w-md space-y-5">
        {/* Identity & emergency status header */}
        <div className="text-center">
          <div className="font-mono text-[11px] font-medium tracking-[0.16em] text-eb-textSec">
            ECHOBEACON · VICTIM TERMINAL
          </div>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-eb-text">
            Emergency Acoustic Beacon
          </h1>
          <p className="mt-1.5 text-sm text-eb-textSec">
            Direct activation control for the EchoBeacon duty-cycled responder.
          </p>
        </div>

        {/* Status panel */}
        <div
          className={`border p-4 text-center ${statusMeta.badgeClass}`}
          role="status"
          aria-live="assertive"
        >
          <div className="font-mono text-xs font-semibold tracking-wider">
            {statusMeta.label}
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-eb-textSec">
            {statusMeta.detail}
          </p>
          {sosState.error && (
            <div className="mt-2.5 border-t border-current/20 pt-2 font-mono text-[10px] text-eb-amber">
              REQUEST FAILED: {sosState.error}
            </div>
          )}
        </div>

        {/* Primary SOS control */}
        <div className="eb-panel flex flex-col items-center gap-5 p-6">
          <button
            type="button"
            disabled={sosState.pending}
            onClick={handleToggle}
            aria-pressed={sosState.active}
            aria-label={sosState.active ? 'Deactivate SOS beacon' : 'Activate SOS beacon'}
            className={`relative flex h-44 w-44 flex-col items-center justify-center rounded-full border-2 font-mono transition-colors focus-visible:outline-offset-4 disabled:cursor-not-allowed disabled:opacity-70 sm:h-48 sm:w-48 ${
              sosState.pending
                ? 'border-eb-amber bg-eb-amber/15 text-eb-amber'
                : sosState.active
                ? sosState.serverConfirmed === true
                  ? 'border-eb-red bg-eb-red/20 text-eb-text hover:bg-eb-red/30'
                  : 'border-eb-amber bg-eb-amber/20 text-eb-text hover:bg-eb-amber/30'
                : 'border-eb-red bg-eb-red text-[#120606] hover:bg-[#f4817e]'
            }`}
          >
            <span className="text-3xl font-bold tracking-[0.14em]">
              {sosState.pending ? 'WAIT' : 'SOS'}
            </span>
            <span className="mt-2 text-[10px] font-semibold tracking-[0.12em]">
              {sosState.pending
                ? sosState.pendingAction === 'ACTIVATING'
                  ? 'ACTIVATING…'
                  : 'DEACTIVATING…'
                : sosState.active
                ? 'ACTIVE'
                : 'PRESS TO ACTIVATE'}
            </span>
          </button>

          {/* Explicit deactivation action when active */}
          {sosState.active && !sosState.pending && (
            <button
              type="button"
              onClick={() => onSetSosActive(false)}
              className="w-full border border-eb-border bg-eb-elevated px-4 py-3 font-mono text-xs font-medium tracking-wider text-eb-text transition-colors hover:border-eb-muted hover:bg-eb-panel"
            >
              CANCEL / DEACTIVATE SOS
            </button>
          )}

          {/* Connection & endpoint metadata */}
          <div className="grid w-full grid-cols-2 gap-2 border-t border-eb-border pt-4 text-[11px]">
            <div>
              <div className="eb-label">Telemetry Link</div>
              <div className="mt-1 font-mono text-eb-text">{connectionState}</div>
            </div>
            <div className="text-right">
              <div className="eb-label">SOS Endpoint</div>
              <div className="mt-1 font-mono text-eb-textSec">POST :5000/sos</div>
            </div>
          </div>
        </div>

        {/* Operational instructions */}
        <div className="eb-panel-alt space-y-2 p-4 text-xs leading-relaxed text-eb-textSec">
          <div className="eb-label">Operational Notes</div>
          <ul className="list-disc space-y-1 pl-4">
            <li>
              Activation sends <code className="font-mono text-eb-text">{'{"active": true}'}</code>{' '}
              directly to the local SOS service.
            </li>
            <li>
              If the service is offline, the button switches to{' '}
              <span className="font-mono text-eb-amber">LOCAL ONLY</span> and does not claim
              rescuers were alerted.
            </li>
            <li>
              Keep the device speaker and microphone unobstructed during acoustic ranging.
            </li>
          </ul>
        </div>

        {/* UI Visual Standby toggle */}
        <div className="flex items-center justify-between border border-eb-border bg-eb-bgAlt px-4 py-3">
          <div>
            <div className="font-mono text-[11px] font-medium tracking-wider text-eb-text">
              UI VISUAL STANDBY
            </div>
            <div className="text-[11px] text-eb-muted">
              Pure-black screen overlay (frontend only)
            </div>
          </div>
          <button
            type="button"
            onClick={() => setVisualStandby(true)}
            className="border border-eb-border bg-eb-panel px-3 py-1.5 font-mono text-[11px] tracking-wider text-eb-textSec transition-colors hover:border-eb-muted hover:text-eb-text"
          >
            ENTER
          </button>
        </div>
      </div>
    </div>
  );
}
