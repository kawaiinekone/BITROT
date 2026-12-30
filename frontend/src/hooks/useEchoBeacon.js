import { useCallback, useEffect, useRef, useState } from 'react';

export const WS_URL = 'ws://localhost:8000/ws';
export const MODE_API_URL = 'http://localhost:8000/mode';
export const SOS_API_URL = 'http://localhost:5000/sos';

export const VALID_MODES = ['LIVE_AUDIO', 'SIM_FPGA', 'REPLAY_LOG'];
export const VALID_TRENDS = ['CLOSER', 'FARTHER', 'STABLE', 'UNKNOWN'];

const INITIAL_RETRY_MS = 500;
const MAX_RETRY_MS = 15_000;
const STALE_THRESHOLD_MS = 1_500;
const STALE_CHECK_INTERVAL_MS = 250;
const REQUEST_TIMEOUT_MS = 5_000;

/**
 * Returns a finite number if valid, otherwise null.
 * Preserves 0 and rejects null, undefined, strings, NaN, and Infinity.
 */
function parseFiniteNumber(value) {
  if (typeof value !== 'number') return null;
  if (!Number.isFinite(value)) return null;
  return value;
}

/**
 * Normalizes a raw WebSocket telemetry payload against the backend
 * TelemetryPacket schema (backend/app/models.py).
 */
function parseTelemetryPacket(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return null;
  }

  const mode = VALID_MODES.includes(raw.mode) ? raw.mode : null;
  const victimId =
    typeof raw.victim_id === 'string' && raw.victim_id.trim().length > 0
      ? raw.victim_id.trim()
      : null;

  // Strictly gate cryptographic verification on boolean true only.
  const hmacSha3Verified = raw.hmac_sha3_verified === true;

  const distanceM = parseFiniteNumber(raw.distance_m);
  const bearingDeg = parseFiniteNumber(raw.bearing_deg);
  const snrDb = parseFiniteNumber(raw.snr_db);

  const trend = VALID_TRENDS.includes(raw.trend) ? raw.trend : 'UNKNOWN';

  const corrPeaks = Array.isArray(raw.corr_peaks)
    ? raw.corr_peaks.map(parseFiniteNumber).filter((v) => v !== null)
    : [];

  return {
    mode,
    victim_id: victimId,
    hmac_sha3_verified: hmacSha3Verified,
    distance_m: distanceM,
    trend,
    bearing_deg: bearingDeg,
    snr_db: snrDb,
    corr_peaks: corrPeaks,
  };
}

/**
 * Computes exponential backoff with +/-25% randomized jitter, capped at 15 s.
 */
function computeBackoffDelay(attempt) {
  const base = Math.min(INITIAL_RETRY_MS * Math.pow(2, attempt), MAX_RETRY_MS);
  const jitter = base * (Math.random() * 0.5 - 0.25);
  return Math.round(Math.min(MAX_RETRY_MS, Math.max(INITIAL_RETRY_MS / 2, base + jitter)));
}

async function fetchWithTimeout(url, options, timeoutMs = REQUEST_TIMEOUT_MS) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

export function useEchoBeacon() {
  const [socketStatus, setSocketStatus] = useState('DISCONNECTED'); // CONNECTED | RECONNECTING | DISCONNECTED
  const [isStale, setIsStale] = useState(false);
  const [telemetry, setTelemetry] = useState(null);
  const [lastFrameAt, setLastFrameAt] = useState(null);
  const [frameCount, setFrameCount] = useState(0);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);

  // Mode control state (updated only on confirmed backend response or telemetry)
  const [confirmedMode, setConfirmedMode] = useState(null);
  const [modePending, setModePending] = useState(false);
  const [modeError, setModeError] = useState(null);
  const modeInFlightRef = useRef(false);

  // SOS state (distinct server-confirmed vs local-only fallback)
  const [sosState, setSosState] = useState({
    active: false,
    pending: false,
    pendingAction: null, // 'ACTIVATING' | 'DEACTIVATING' | null
    serverConfirmed: null, // true | false | null (never transmitted)
    responderRunning: null,
    responderState: null,
    error: null,
    lastUpdatedAt: null,
  });
  const sosInFlightRef = useRef(false);

  const wsRef = useRef(null);
  const reconnectTimerRef = useRef(null);
  const retryAttemptRef = useRef(0);
  const lastFrameTimeRef = useRef(null);
  const unmountedRef = useRef(false);

  const clearReconnectTimer = useCallback(() => {
    if (reconnectTimerRef.current !== null) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    unmountedRef.current = false;

    const scheduleReconnect = () => {
      if (unmountedRef.current) return;
      clearReconnectTimer();

      const delay = computeBackoffDelay(retryAttemptRef.current);
      retryAttemptRef.current += 1;
      setReconnectAttempt(retryAttemptRef.current);
      setSocketStatus('RECONNECTING');

      reconnectTimerRef.current = setTimeout(() => {
        reconnectTimerRef.current = null;
        if (!unmountedRef.current) {
          connect();
        }
      }, delay);
    };

    const connect = () => {
      if (unmountedRef.current) return;

      // Prevent duplicate sockets when CONNECTING (0) or OPEN (1).
      if (
        wsRef.current &&
        (wsRef.current.readyState === WebSocket.CONNECTING ||
          wsRef.current.readyState === WebSocket.OPEN)
      ) {
        return;
      }

      let socket;
      try {
        socket = new WebSocket(WS_URL);
      } catch {
        scheduleReconnect();
        return;
      }

      wsRef.current = socket;

      socket.onopen = () => {
        if (unmountedRef.current || wsRef.current !== socket) {
          socket.close();
          return;
        }
        // Reset backoff after a successful connection.
        retryAttemptRef.current = 0;
        setReconnectAttempt(0);
        setSocketStatus('CONNECTED');
      };

      socket.onmessage = (event) => {
        if (unmountedRef.current || wsRef.current !== socket) return;
        let parsed;
        try {
          parsed = JSON.parse(event.data);
        } catch {
          return;
        }

        const packet = parseTelemetryPacket(parsed);
        if (!packet) return;

        const now = Date.now();
        lastFrameTimeRef.current = now;
        setTelemetry(packet);
        setLastFrameAt(now);
        setIsStale(false);
        setFrameCount((count) => count + 1);
        if (packet.mode) {
          setConfirmedMode(packet.mode);
        }
      };

      socket.onerror = () => {
        // Close will handle transition and reconnection cleanly.
        if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) {
          socket.close();
        }
      };

      socket.onclose = () => {
        if (wsRef.current === socket) {
          wsRef.current = null;
        }
        if (unmountedRef.current) return;
        if (lastFrameTimeRef.current !== null) {
          setIsStale(true);
        }
        scheduleReconnect();
      };
    };

    connect();

    // Periodic staleness monitor (> 1.5 s without a valid frame).
    const staleTimer = setInterval(() => {
      if (unmountedRef.current) return;
      const last = lastFrameTimeRef.current;
      if (last === null) {
        // Socket may be open but no telemetry packet received yet.
        setIsStale(false);
        return;
      }
      if (Date.now() - last > STALE_THRESHOLD_MS) {
        setIsStale(true);
      }
    }, STALE_CHECK_INTERVAL_MS);

    return () => {
      unmountedRef.current = true;
      clearReconnectTimer();
      clearInterval(staleTimer);
      if (wsRef.current) {
        const socket = wsRef.current;
        wsRef.current = null;
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        socket.close();
      }
      setSocketStatus('DISCONNECTED');
    };
  }, [clearReconnectTimer]);

  // Derived connection status distinguishing CONNECTED, STALE, RECONNECTING, DISCONNECTED.
  const connectionState =
    socketStatus === 'CONNECTED' && isStale ? 'STALE' : socketStatus;

  const switchMode = useCallback(async (nextMode) => {
    if (!VALID_MODES.includes(nextMode)) {
      setModeError(`Invalid operating mode: ${String(nextMode)}`);
      return false;
    }
    if (modeInFlightRef.current) {
      return false;
    }

    modeInFlightRef.current = true;
    setModePending(true);
    setModeError(null);

    try {
      const response = await fetchWithTimeout(MODE_API_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: nextMode }),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status} ${response.statusText || 'Error'}`.trim());
      }

      const data = await response.json();
      if (!data || !VALID_MODES.includes(data.mode)) {
        throw new Error('Backend returned an invalid mode confirmation payload.');
      }

      setConfirmedMode(data.mode);
      return true;
    } catch (err) {
      const message =
        err?.name === 'AbortError'
          ? 'Mode switch timed out after 5 s.'
          : err?.message || 'Unable to reach mode endpoint.';
      setModeError(message);
      return false;
    } finally {
      modeInFlightRef.current = false;
      setModePending(false);
    }
  }, []);

  const setSosActive = useCallback(async (active) => {
    const desired = Boolean(active);
    if (sosInFlightRef.current) {
      return false;
    }

    sosInFlightRef.current = true;
    setSosState((prev) => ({
      ...prev,
      pending: true,
      pendingAction: desired ? 'ACTIVATING' : 'DEACTIVATING',
      error: null,
    }));

    try {
      const response = await fetchWithTimeout(SOS_API_URL, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ active: desired }),
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status} ${response.statusText || 'Error'}`.trim());
      }

      const data = await response.json();
      if (!data || typeof data.active !== 'boolean') {
        throw new Error('Backend returned an invalid SOS confirmation payload.');
      }

      setSosState({
        active: data.active,
        pending: false,
        pendingAction: null,
        serverConfirmed: true,
        responderRunning: typeof data.responder_running === 'boolean' ? data.responder_running : null,
        responderState: typeof data.responder_state === 'string' ? data.responder_state : null,
        error: null,
        lastUpdatedAt: Date.now(),
      });
      return true;
    } catch (err) {
      const message =
        err?.name === 'AbortError'
          ? 'SOS request timed out (5 s). Local state only.'
          : err?.message || 'SOS server unreachable. Local state only.';

      // Honest local fallback: preserve local emergency state without claiming server receipt.
      setSosState({
        active: desired,
        pending: false,
        pendingAction: null,
        serverConfirmed: false,
        responderRunning: null,
        responderState: null,
        error: message,
        lastUpdatedAt: Date.now(),
      });
      return false;
    } finally {
      sosInFlightRef.current = false;
    }
  }, []);

  return {
    connectionState,
    socketStatus,
    isStale,
    hasTelemetry: telemetry !== null,
    telemetry,
    lastFrameAt,
    frameCount,
    reconnectAttempt,
    confirmedMode,
    modePending,
    modeError,
    switchMode,
    sosState,
    setSosActive,
  };
}
