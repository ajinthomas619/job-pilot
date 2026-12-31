"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import {
  type MouseEvent as ReactMouseEvent,
  type FormEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

import { PageHeader } from "@/components/PageHeader";
import {
  type AutomationSessionRead,
  type CaptchaInteractionRequest,
  cancelAutomationSession,
  createAutomationSessionInteraction,
  getAccessToken,
  getAutomationSession,
  getAutomationSessionScreenshot,
  getAutomationSessionSnapshot,
  refreshSessionViaCookie,
  verifyAutomationSession,
} from "@/lib/api";
import {
  PROVIDER_LABELS,
  SESSION_STATE_BADGE_CLASSES,
  SESSION_STATE_LABELS,
  blobToDataUrl,
  buildCaptchaWsUrl,
  describeFailureCategory,
  describeStage,
  extractApiErrorMessage,
  formatDateTime,
  formatRemainingSeconds,
  isSessionTerminal,
  parseCaptchaWsMessage,
  remainingSecondsUntil,
} from "@/lib/captcha";
import { APP_ROUTES } from "@/lib/constants";

type WsStatus =
  | "connecting"
  | "open"
  | "reconnecting"
  | "unauthorized"
  | "terminal"
  | "idle";

const QUICK_KEYS: { key: string; label: string }[] = [
  { key: "Enter", label: "Enter" },
  { key: "Tab", label: "Tab" },
  { key: "Escape", label: "Esc" },
  { key: "Backspace", label: "⌫ Backspace" },
  { key: "ArrowUp", label: "↑ Up" },
  { key: "ArrowDown", label: "↓ Down" },
  { key: "ArrowLeft", label: "← Left" },
  { key: "ArrowRight", label: "→ Right" },
];

const TERMINAL_BANNERS: Record<
  "completed" | "failed" | "expired" | "interrupted",
  { title: string; body: string; classes: string }
> = {
  completed: {
    title: "Verification completed — workflow resumed on the same page",
    body: "JobPilot independently verified the outcome and continued the preserved browser session. Check the application on the pipeline board for its final status (any non-CAPTCHA missing fields still need attention).",
    classes: "border-emerald-800 bg-emerald-950/50 text-emerald-100",
  },
  failed: {
    title: "Session failed — automation stopped without auto-resuming",
    body: "JobPilot stopped safely rather than submitting over an unresolved challenge or resuming twice. This session is terminal and will never resume. Start a new form run from the pipeline to retry.",
    classes: "border-rose-800 bg-rose-950/50 text-rose-100",
  },
  expired: {
    title: "Session expired — it will never auto-resume",
    body: "The verification window elapsed before the challenge was verified. Expired sessions never resume or submit later, and their browser session has been closed. Start a fresh form run from the pipeline.",
    classes: "border-amber-800 bg-amber-950/50 text-amber-100",
  },
  interrupted: {
    title: "Session interrupted — it will never auto-resume",
    body: "The session was cancelled, the browser/page closed, or the hosting worker was interrupted. Interrupted sessions never resume automatically. Start a new form run from the pipeline.",
    classes: "border-zinc-700 bg-zinc-900/80 text-zinc-100",
  },
};

const WS_STATUS_LABELS: Record<WsStatus, { text: string; dotClass: string }> = {
  connecting: { text: "Connecting live stream...", dotClass: "bg-sky-400 animate-pulse" },
  open: { text: "Live WebSocket stream connected", dotClass: "bg-emerald-400" },
  reconnecting: { text: "Live stream reconnecting — REST polling active", dotClass: "bg-amber-400" },
  unauthorized: {
    text: "Live stream unavailable (auth or access) — REST polling active",
    dotClass: "bg-zinc-500",
  },
  terminal: { text: "Live stream closed (session ended)", dotClass: "bg-zinc-500" },
  idle: { text: "Live stream closed — REST polling active", dotClass: "bg-zinc-500" },
};

export default function CaptchaConsolePage() {
  const params = useParams<{ sessionId: string }>();
  const sessionId = params.sessionId;

  const [session, setSession] = useState<AutomationSessionRead | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [wsStatus, setWsStatus] = useState<WsStatus>("connecting");
  const [reconnectNonce, setReconnectNonce] = useState<number>(0);

  const [frameSrc, setFrameSrc] = useState<string | null>(null);
  const [lastFrameAt, setLastFrameAt] = useState<number | null>(null);
  const [snapshotSrc, setSnapshotSrc] = useState<string | null>(null);
  const [snapshotChecked, setSnapshotChecked] = useState<boolean>(false);
  const [screenshotNote, setScreenshotNote] = useState<string | null>(null);

  const [commandError, setCommandError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [confirmCancel, setConfirmCancel] = useState<boolean>(false);
  const [textInput, setTextInput] = useState<string>("");
  const [scrollDelta, setScrollDelta] = useState<string>("450");
  const [clickMarker, setClickMarker] = useState<{ leftPct: number; topPct: number } | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const wsRef = useRef<WebSocket | null>(null);
  const terminalRef = useRef<boolean>(false);
  const stateRef = useRef<AutomationSessionRead["state"] | null>(null);
  const wsStatusRef = useRef<WsStatus>("connecting");
  const lastWsFrameAtRef = useRef<number>(0);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const markerTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const screenshotSeqRef = useRef<number>(0);
  const snapshotRequestedRef = useRef<string | null>(null);
  const confirmCancelTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const terminal = session !== null && isSessionTerminal(session.state);
  const canInteract = session?.state === "waiting_for_captcha" && !terminal;
  const canVerify = session?.state === "waiting_for_captcha" && !terminal;
  const canCancel = session !== null && !terminal;

  const applySession = useCallback((next: AutomationSessionRead) => {
    stateRef.current = next.state;
    if (isSessionTerminal(next.state)) {
      terminalRef.current = true;
      setConfirmCancel(false);
    }
    setSession(next);
  }, []);

  useEffect(() => {
    wsStatusRef.current = wsStatus;
  }, [wsStatus]);

  useEffect(() => {
    stateRef.current = session?.state ?? null;
    if (session && isSessionTerminal(session.state)) {
      terminalRef.current = true;
    }
  }, [session]);

  const refreshSessionOnce = useCallback(
    async (surfaceErrors: boolean): Promise<AutomationSessionRead | null> => {
      try {
        const response = await getAutomationSession({ path: { session_id: sessionId } });
        if (response.data) {
          applySession(response.data);
          if (surfaceErrors) setLoadError(null);
          return response.data;
        }
        const message = extractApiErrorMessage(
          response.error,
          response.response?.status === 404
            ? "Automation session not found or not accessible to this account."
            : "Could not load automation session."
        );
        if (surfaceErrors || !response.response || response.response.status === 404) {
          setLoadError(message);
        }
        return null;
      } catch (error) {
        if (surfaceErrors) {
          setLoadError(error instanceof Error ? error.message : "Could not load automation session.");
        }
        return null;
      }
    },
    [applySession, sessionId]
  );

  // Initial load + REST polling fallback when WebSocket is not delivering live state.
  useEffect(() => {
    void refreshSessionOnce(true);
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      if (wsStatusRef.current !== "open" || !terminalRef.current) {
        void refreshSessionOnce(false);
      }
    }, 2500);
    return () => clearInterval(timer);
  }, [refreshSessionOnce]);

  // REST screenshot fallback whenever live WS frames are not fresh.
  useEffect(() => {
    const timer = setInterval(() => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      const currentState = stateRef.current;
      if (currentState !== "waiting_for_captcha" && currentState !== "verifying") return;
      if (
        wsStatusRef.current === "open" &&
        Date.now() - lastWsFrameAtRef.current < 3000
      ) {
        return;
      }

      const seq = ++screenshotSeqRef.current;
      void (async () => {
        try {
          const response = await getAutomationSessionScreenshot({
            path: { session_id: sessionId },
            parseAs: "blob",
          });
          if (seq !== screenshotSeqRef.current) return;
          if (response.data instanceof Blob && response.data.size > 0) {
            if (Date.now() - lastWsFrameAtRef.current > 2500) {
              const dataUrl = await blobToDataUrl(response.data);
              if (seq === screenshotSeqRef.current) {
                setFrameSrc(dataUrl);
                setLastFrameAt(Date.now());
                setScreenshotNote(null);
              }
            }
          } else if (!terminalRef.current && response.response?.status !== 429) {
            setScreenshotNote("Waiting for next live screenshot from the browser session...");
          }
        } catch {
          if (seq === screenshotSeqRef.current && !terminalRef.current) {
            setScreenshotNote("Live screenshot temporarily unavailable; retrying...");
          }
        }
      })();
    }, 1800);
    return () => clearInterval(timer);
  }, [sessionId]);

  // Load initial handoff snapshot once terminal (live browser is closed at that point).
  useEffect(() => {
    if (!terminal || snapshotRequestedRef.current === sessionId) return;
    snapshotRequestedRef.current = sessionId;
    let cancelled = false;

    void (async () => {
      try {
        const response = await getAutomationSessionSnapshot({
          path: { session_id: sessionId },
          parseAs: "blob",
        });
        if (cancelled) return;
        if (response.data instanceof Blob && response.data.size > 0) {
          const dataUrl = await blobToDataUrl(response.data);
          if (!cancelled) setSnapshotSrc(dataUrl);
        }
      } catch {
        // Snapshot is optional; fall back to last streamed frame.
      } finally {
        if (!cancelled) setSnapshotChecked(true);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [sessionId, terminal]);

  // Live WebSocket stream with bounded exponential backoff and subprotocol bearer auth.
  useEffect(() => {
    let disposed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pingTimer: ReturnType<typeof setInterval> | null = null;
    let attempts = 0;
    let currentSocket: WebSocket | null = null;

    const clearPing = () => {
      if (pingTimer !== null) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
    };

    const scheduleReconnect = () => {
      if (disposed || terminalRef.current || reconnectTimer !== null) return;
      const delayMs = Math.min(15000, 1000 * 2 ** Math.min(attempts, 4));
      setWsStatus("reconnecting");
      reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        void openSocket();
      }, delayMs);
    };

    const openSocket = async () => {
      if (disposed || terminalRef.current) return;
      setWsStatus(attempts === 0 ? "connecting" : "reconnecting");

      let token = getAccessToken();
      if (!token) token = await refreshSessionViaCookie();
      if (disposed || terminalRef.current) return;
      if (!token) {
        setWsStatus("unauthorized");
        return;
      }

      let ws: WebSocket;
      try {
        ws = new WebSocket(buildCaptchaWsUrl(sessionId), ["bearer", token]);
      } catch {
        attempts += 1;
        scheduleReconnect();
        return;
      }
      currentSocket = ws;
      wsRef.current = ws;

      ws.onopen = () => {
        if (disposed || currentSocket !== ws) return;
        attempts = 0;
        setWsStatus("open");
        setCommandError((previous) =>
          previous === "Live stream disconnected." ? null : previous
        );
        try {
          ws.send(JSON.stringify({ type: "ping" }));
        } catch {
          // Socket already closing.
        }
        clearPing();
        pingTimer = setInterval(() => {
          if (ws.readyState === WebSocket.OPEN) {
            try {
              ws.send(JSON.stringify({ type: "ping" }));
            } catch {
              // Ignore send race on closing socket.
            }
          }
        }, 25_000);
      };

      ws.onmessage = (event: MessageEvent) => {
        if (disposed || currentSocket !== ws || typeof event.data !== "string") return;
        const message = parseCaptchaWsMessage(event.data);
        if (!message) return;
        if (message.type === "state") {
          applySession(message.session);
        } else if (message.type === "frame") {
          lastWsFrameAtRef.current = Date.now();
          setFrameSrc(`data:image/png;base64,${message.data}`);
          setLastFrameAt(lastWsFrameAtRef.current);
          setScreenshotNote(null);
        } else if (message.type === "ack") {
          setCommandError(null);
        } else if (message.type === "error") {
          setCommandError(
            message.code === "rate_limited"
              ? "Input rate limit reached — wait a moment between clicks or keystrokes."
              : message.message
          );
          setBusyAction(null);
        }
      };

      ws.onclose = (event: CloseEvent) => {
        clearPing();
        if (wsRef.current === ws) wsRef.current = null;
        if (disposed) return;

        if (event.code === 1000 || event.code === 4409) {
          terminalRef.current = true;
          setWsStatus("terminal");
          void refreshSessionOnce(false);
          return;
        }
        if (event.code === 4401 || event.code === 4403 || event.code === 4404) {
          setWsStatus("unauthorized");
          if (event.code === 4404) {
            setLoadError("Automation session not found or not accessible to this account.");
          }
          return;
        }
        attempts += 1;
        scheduleReconnect();
      };

      ws.onerror = () => {
        // Browsers fire onclose right after onerror; connection recovery is handled there.
      };
    };

    void openSocket();

    return () => {
      disposed = true;
      if (reconnectTimer !== null) clearTimeout(reconnectTimer);
      clearPing();
      const ws = wsRef.current ?? currentSocket;
      if (wsRef.current === ws) wsRef.current = null;
      if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
        ws.onopen = null;
        ws.onmessage = null;
        ws.onclose = null;
        ws.onerror = null;
        try {
          ws.close(1000, "console closed");
        } catch {
          // Ignore close race.
        }
      }
    };
  }, [applySession, reconnectNonce, refreshSessionOnce, sessionId]);

  // 1-second clock for smooth expiry countdown and frame age.
  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  // Auto-dismiss inline cancel confirmation after a few seconds.
  useEffect(() => {
    if (!confirmCancel) return;
    confirmCancelTimerRef.current = setTimeout(() => setConfirmCancel(false), 4000);
    return () => {
      if (confirmCancelTimerRef.current !== null) {
        clearTimeout(confirmCancelTimerRef.current);
        confirmCancelTimerRef.current = null;
      }
    };
  }, [confirmCancel]);

  useEffect(
    () => () => {
      if (markerTimerRef.current !== null) clearTimeout(markerTimerRef.current);
    },
    []
  );

  const refreshScreenshotManually = async () => {
    setScreenshotNote(null);
    try {
      const response = await getAutomationSessionScreenshot({
        path: { session_id: sessionId },
        parseAs: "blob",
      });
      if (response.data instanceof Blob && response.data.size > 0) {
        lastWsFrameAtRef.current = Date.now();
        setFrameSrc(await blobToDataUrl(response.data));
        setLastFrameAt(Date.now());
      } else {
        setScreenshotNote(
          response.response?.status === 429
            ? "Screenshot rate limit reached — retry in a moment."
            : "Live screenshot unavailable right now."
        );
      }
    } catch (error) {
      setScreenshotNote(error instanceof Error ? error.message : "Could not fetch screenshot.");
    }
  };

  const sendWsObject = (payload: Record<string, unknown>): boolean => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      try {
        ws.send(JSON.stringify(payload));
        return true;
      } catch {
        return false;
      }
    }
    return false;
  };

  const sendInteraction = async (request: CaptchaInteractionRequest) => {
    if (!canInteract || !session) {
      setCommandError("User input is only accepted while the session is waiting for verification.");
      return;
    }
    setCommandError(null);

    // Non-idempotent input commands are dispatched over exactly one transport (never replayed
    // blindly on another transport, which could double-click or double-type).
    if (wsStatus === "open") {
      const wsCommand: Record<string, unknown> =
        request.action === "click"
          ? { type: "click", x: request.x, y: request.y }
          : request.action === "type_text"
            ? { type: "type_text", text: request.text }
            : request.action === "press_key"
              ? { type: "press_key", key: request.key }
              : { type: "scroll", delta_x: request.delta_x ?? 0, delta_y: request.delta_y ?? 0 };
      if (sendWsObject(wsCommand)) {
        return;
      }
      // Socket was closing between check and send; fall back to REST once for this click.
    }

    setBusyAction("interaction");
    try {
      const response = await createAutomationSessionInteraction({
        path: { session_id: sessionId },
        body: request,
      });
      if (response.data) {
        applySession(response.data.session);
        setTimeout(() => void refreshScreenshotManually(), 250);
      } else {
        setCommandError(
          extractApiErrorMessage(response.error, "Input command could not be dispatched.")
        );
        if (response.response?.status === 409) {
          void refreshSessionOnce(false);
        }
      }
    } catch (error) {
      setCommandError(error instanceof Error ? error.message : "Input command failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleImageClick = (event: ReactMouseEvent<HTMLImageElement>) => {
    const img = imgRef.current;
    if (!img || !canInteract) return;
    const rect = img.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const naturalWidth = img.naturalWidth || rect.width;
    const naturalHeight = img.naturalHeight || rect.height;

    const relX = (event.clientX - rect.left) / rect.width;
    const relY = (event.clientY - rect.top) / rect.height;
    const x = Math.min(naturalWidth - 1, Math.max(0, Math.round(relX * naturalWidth)));
    const y = Math.min(naturalHeight - 1, Math.max(0, Math.round(relY * naturalHeight)));

    setClickMarker({ leftPct: (x / naturalWidth) * 100, topPct: (y / naturalHeight) * 100 });
    if (markerTimerRef.current !== null) clearTimeout(markerTimerRef.current);
    markerTimerRef.current = setTimeout(() => setClickMarker(null), 700);

    void sendInteraction({ action: "click", x, y });
  };

  const handleTypeText = (event: FormEvent) => {
    event.preventDefault();
    const text = textInput;
    if (!text || text.length > 200 || text.includes("\u0000")) {
      setCommandError("Enter between 1 and 200 characters (no NUL bytes) to type.");
      return;
    }
    setTextInput("");
    void sendInteraction({ action: "type_text", text });
  };

  const handleScrollSubmit = (event: FormEvent) => {
    event.preventDefault();
    const parsed = Number(scrollDelta);
    if (!Number.isFinite(parsed) || Math.abs(parsed) > 1200 || parsed === 0) {
      setCommandError("Scroll delta must be between -1200 and 1200 (non-zero).");
      return;
    }
    void sendInteraction({ action: "scroll", delta_x: 0, delta_y: parsed });
  };

  const handleVerify = async () => {
    if (!session || isSessionTerminal(session.state)) return;
    setCommandError(null);
    setActionNotice("Checking CAPTCHA status and independently validating the application state...");

    if (wsStatus === "open" && sendWsObject({ type: "verify" })) {
      return;
    }

    setBusyAction("verify");
    try {
      const response = await verifyAutomationSession({
        path: { session_id: sessionId },
        query: { wait_seconds: 12 },
      });
      if (response.data) {
        applySession(response.data);
      } else {
        setActionNotice(null);
        setCommandError(
          extractApiErrorMessage(response.error, "Verification could not be started.")
        );
        void refreshSessionOnce(false);
      }
    } catch (error) {
      setActionNotice(null);
      setCommandError(error instanceof Error ? error.message : "Verification request failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancelClick = () => {
    if (!canCancel || !session) return;
    if (!confirmCancel) {
      setConfirmCancel(true);
      return;
    }
    setConfirmCancel(false);
    setCommandError(null);
    void executeCancel();
  };

  const executeCancel = async () => {
    if (wsStatus === "open" && sendWsObject({ type: "cancel" })) {
      setActionNotice("Interrupt requested on the live session.");
      return;
    }
    setBusyAction("cancel");
    try {
      const response = await cancelAutomationSession({ path: { session_id: sessionId } });
      if (response.data) {
        applySession(response.data.session);
        setActionNotice("Session interrupted. It will never auto-resume.");
      } else {
        setCommandError(extractApiErrorMessage(response.error, "Could not cancel session."));
        void refreshSessionOnce(false);
      }
    } catch (error) {
      setCommandError(error instanceof Error ? error.message : "Cancel request failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const remainingSeconds = session
    ? terminal
      ? 0
      : remainingSecondsUntil(session.expires_at, nowMs)
    : 0;
  const failureDescription = describeFailureCategory(session?.failure_category ?? null);
  const displayImageSrc = terminal ? (snapshotSrc ?? frameSrc) : frameSrc;
  const wsBadge = WS_STATUS_LABELS[wsStatus];
  const isBusy = busyAction !== null || session?.state === "verifying" || session?.state === "resuming";

  if (loadError && !session) {
    return (
      <div className="space-y-6">
        <Link href={APP_ROUTES.CAPTCHA} className="text-xs text-sky-400 hover:underline">
          ← Back to CAPTCHA handoffs
        </Link>
        <div className="rounded-xl border border-rose-800 bg-rose-950/40 px-6 py-8 text-sm text-rose-100">
          <div className="text-base font-semibold">Session unavailable</div>
          <p className="mt-2 text-rose-200/80">{loadError}</p>
          <div className="mt-4 flex gap-3">
            <button
              type="button"
              onClick={() => {
                setLoadError(null);
                void refreshSessionOnce(true);
              }}
              className="rounded-lg border border-rose-700 px-3 py-1.5 text-xs font-medium text-rose-100 hover:bg-rose-900/50"
            >
              Retry
            </button>
            <Link
              href={APP_ROUTES.CAPTCHA}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
            >
              All handoffs
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link href={APP_ROUTES.CAPTCHA} className="text-xs text-sky-400 hover:text-sky-300 hover:underline">
          ← Back to CAPTCHA handoffs
        </Link>
        {session && (
          <Link
            href={APP_ROUTES.PIPELINE}
            className="text-xs text-zinc-400 hover:text-zinc-200 hover:underline"
          >
            View pipeline board
          </Link>
        )}
      </div>

      <PageHeader
        title="CAPTCHA Verification Console"
        description={
          session
            ? `Session ${session.id.slice(0, 8)} · Application ${session.application_id.slice(0, 8)}`
            : `Session ${sessionId}`
        }
        actions={
          session && (
            <span
              className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-semibold ${
                SESSION_STATE_BADGE_CLASSES[session.state]
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  session.state === "waiting_for_captcha"
                    ? "animate-pulse bg-amber-400"
                    : "bg-current"
                }`}
              />
              {SESSION_STATE_LABELS[session.state]}
            </span>
          )
        }
      />

      {session && isSessionTerminal(session.state) && (
        <div className={`rounded-xl border px-5 py-4 text-sm ${TERMINAL_BANNERS[session.state].classes}`}>
          <div className="font-semibold">{TERMINAL_BANNERS[session.state].title}</div>
          <p className="mt-1.5 text-xs leading-relaxed opacity-90">
            {TERMINAL_BANNERS[session.state].body}
          </p>
          {failureDescription && (
            <p className="mt-2 rounded bg-black/25 px-3 py-2 text-xs font-medium">
              Outcome detail: {failureDescription}
            </p>
          )}
        </div>
      )}

      {session && !terminal && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-800 bg-[#111114] px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="text-xs text-zinc-400">Expires in</div>
            <div
              className={`font-mono text-2xl font-semibold tabular-nums ${
                remainingSeconds < 60 ? "text-rose-300" : remainingSeconds < 120 ? "text-amber-300" : "text-white"
              }`}
            >
              {formatRemainingSeconds(remainingSeconds)}
            </div>
          </div>
          <p className="max-w-xl text-xs text-zinc-400">
            When the timer reaches zero, the session becomes{" "}
            <span className="text-zinc-200">EXPIRED</span> and its browser closes. It will never resume
            or submit after expiry.
          </p>
        </div>
      )}

      {session?.state === "waiting_for_captcha" && failureDescription && (
        <div className="rounded-xl border border-amber-800/70 bg-amber-950/40 px-4 py-3 text-xs text-amber-100">
          <span className="font-semibold">Validation feedback: </span>
          {failureDescription}
        </div>
      )}

      {session?.state === "verifying" && (
        <div className="rounded-xl border border-sky-800/80 bg-sky-950/50 px-4 py-3 text-xs text-sky-100">
          Independently validating CAPTCHA state and form usability on the preserved page. User input
          is temporarily paused during validation.
        </div>
      )}

      {session?.state === "resuming" && (
        <div className="rounded-xl border border-sky-800/80 bg-sky-950/50 px-4 py-3 text-xs text-sky-100">
          Verification succeeded — resuming the workflow on the same browser context and page.
        </div>
      )}

      {commandError && (
        <div className="flex items-start justify-between gap-4 rounded-lg border border-rose-800/80 bg-rose-950/40 px-4 py-3 text-xs text-rose-100">
          <span>{commandError}</span>
          <button
            type="button"
            onClick={() => setCommandError(null)}
            className="text-rose-300 hover:text-white"
            aria-label="Dismiss error"
          >
            ✕
          </button>
        </div>
      )}

      {actionNotice && (
        <div className="rounded-lg border border-sky-800/70 bg-sky-950/40 px-4 py-3 text-xs text-sky-100">
          {actionNotice}
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-4">
          <div className="rounded-xl border border-zinc-800 bg-[#111114]">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-800 px-4 py-3">
              <div className="flex items-center gap-2 text-xs text-zinc-300">
                <span className={`h-2 w-2 rounded-full ${wsBadge.dotClass}`} />
                <span>{wsBadge.text}</span>
                {lastFrameAt && !terminal && (
                  <span className="font-mono text-[11px] text-zinc-500">
                    · frame {Math.max(0, Math.round((nowMs - lastFrameAt) / 1000))}s ago
                  </span>
                )}
              </div>
              {!terminal && (
                <button
                  type="button"
                  onClick={() => void refreshScreenshotManually()}
                  className="rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800"
                >
                  Refresh screenshot
                </button>
              )}
            </div>

            <div className="p-4">
              {displayImageSrc ? (
                <div className="relative w-full overflow-hidden rounded-lg border border-zinc-800 bg-black">
                  {/* Plain img avoids next/image remote URL optimization for data URLs */}
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    ref={imgRef}
                    src={displayImageSrc}
                    alt={
                      terminal
                        ? "Snapshot from the CAPTCHA session (browser session has ended)"
                        : "Live browser viewport — click to interact with the page"
                    }
                    onClick={handleImageClick}
                    draggable={false}
                    className={`block h-auto w-full select-none ${
                      canInteract
                        ? "cursor-crosshair"
                        : terminal
                          ? "cursor-default"
                          : "cursor-wait"
                    }`}
                  />
                  {clickMarker && canInteract && (
                    <div
                      className="pointer-events-none absolute h-5 w-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-amber-300 bg-amber-400/40 shadow"
                      style={{ left: `${clickMarker.leftPct}%`, top: `${clickMarker.topPct}%` }}
                    />
                  )}
                </div>
              ) : (
                <div className="flex h-72 flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-zinc-800 bg-zinc-950/60 px-4 text-center text-xs text-zinc-400">
                  <p>
                    {terminal
                      ? snapshotChecked
                        ? "No snapshot was retained for this completed session."
                        : "Loading retained handoff snapshot..."
                      : screenshotNote ?? "Waiting for the first browser frame..."}
                  </p>
                </div>
              )}

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-zinc-400">
                {terminal ? (
                  <span>
                    {snapshotSrc
                      ? "Showing retained initial handoff snapshot (live browser has closed)."
                      : "Showing last streamed frame before the session ended."}
                  </span>
                ) : canInteract ? (
                  <span>
                    Click directly on the image to click that exact point in the live page. Coordinate
                    scaling is handled for you.
                  </span>
                ) : (
                  <span>User input is paused until the session returns to “Waiting for you”.</span>
                )}
                {screenshotNote && !terminal && <span className="text-amber-300">{screenshotNote}</span>}
              </div>
            </div>
          </div>

          {/* Control deck below the viewport */}
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <form
              onSubmit={handleTypeText}
              className="space-y-2.5 rounded-xl border border-zinc-800 bg-[#111114] p-4"
            >
              <div className="text-xs font-semibold text-zinc-200">Type text</div>
              <input
                type="text"
                value={textInput}
                maxLength={200}
                disabled={!canInteract || busyAction !== null}
                onChange={(event) => setTextInput(event.target.value)}
                placeholder="Text for focused field"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs text-white placeholder-zinc-600 focus:border-sky-500 focus:outline-none disabled:opacity-50"
              />
              <button
                type="submit"
                disabled={!canInteract || busyAction !== null || !textInput}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-100 hover:bg-zinc-800 disabled:opacity-40"
              >
                Send keystrokes
              </button>
              <p className="text-[10px] leading-snug text-zinc-500">
                Click a field in the browser image first to focus it. Max 200 characters.
              </p>
            </form>

            <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-[#111114] p-4">
              <div className="text-xs font-semibold text-zinc-200">Special keys</div>
              <div className="grid grid-cols-2 gap-1.5">
                {QUICK_KEYS.map((item) => (
                  <button
                    key={item.key}
                    type="button"
                    disabled={!canInteract || busyAction !== null}
                    onClick={() => void sendInteraction({ action: "press_key", key: item.key })}
                    className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 font-mono text-[11px] text-zinc-200 hover:border-zinc-600 hover:bg-zinc-900 disabled:opacity-40"
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            </div>

            <form
              onSubmit={handleScrollSubmit}
              className="space-y-2.5 rounded-xl border border-zinc-800 bg-[#111114] p-4"
            >
              <div className="text-xs font-semibold text-zinc-200">Scroll page</div>
              <div className="grid grid-cols-2 gap-1.5">
                <button
                  type="button"
                  disabled={!canInteract || busyAction !== null}
                  onClick={() => void sendInteraction({ action: "scroll", delta_x: 0, delta_y: -450 })}
                  className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900 disabled:opacity-40"
                >
                  ↑ Scroll up
                </button>
                <button
                  type="button"
                  disabled={!canInteract || busyAction !== null}
                  onClick={() => void sendInteraction({ action: "scroll", delta_x: 0, delta_y: 450 })}
                  className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-xs text-zinc-200 hover:bg-zinc-900 disabled:opacity-40"
                >
                  ↓ Scroll down
                </button>
              </div>
              <div className="flex gap-1.5">
                <input
                  type="number"
                  min={-1200}
                  max={1200}
                  value={scrollDelta}
                  disabled={!canInteract || busyAction !== null}
                  onChange={(event) => setScrollDelta(event.target.value)}
                  aria-label="Scroll delta Y in pixels"
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-white focus:border-sky-500 focus:outline-none disabled:opacity-50"
                />
                <button
                  type="submit"
                  disabled={!canInteract || busyAction !== null}
                  className="rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                >
                  Go
                </button>
              </div>
              <p className="text-[10px] text-zinc-500">Pixels (−1200 to 1200). Negative scrolls up.</p>
            </form>
          </div>
        </div>

        <div className="space-y-4">
          <div className="space-y-3 rounded-xl border border-zinc-800 bg-[#111114] p-5">
            <div className="text-xs font-semibold uppercase tracking-wide text-zinc-400">
              Verification actions
            </div>

            {!terminal && (
              <p className="text-xs leading-relaxed text-zinc-400">
                Complete the CAPTCHA inside the browser image, then click{" "}
                <span className="text-zinc-200">Verify &amp; Resume</span>. JobPilot checks the page
                itself — CAPTCHA disappearance alone is never sufficient.
              </p>
            )}

            <button
              type="button"
              disabled={!canVerify || isBusy || busyAction !== null}
              onClick={() => void handleVerify()}
              className="w-full rounded-lg bg-emerald-400 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-300 disabled:opacity-40"
            >
              {busyAction === "verify"
                ? "Verifying..."
                : session?.state === "verifying"
                  ? "Verification in progress..."
                  : session?.state === "resuming"
                    ? "Resuming workflow..."
                    : "Verify & Resume"}
            </button>

            {!terminal && (
              <button
                type="button"
                disabled={!canCancel || busyAction !== null}
                onClick={handleCancelClick}
                className={`w-full rounded-lg border px-4 py-2 text-xs font-medium transition disabled:opacity-40 ${
                  confirmCancel
                    ? "border-rose-500 bg-rose-600 text-white hover:bg-rose-500"
                    : "border-rose-900 bg-rose-950/40 text-rose-300 hover:bg-rose-950/80"
                }`}
              >
                {confirmCancel
                  ? "Click again to confirm interrupt (closes browser)"
                  : "Interrupt & close session"}
              </button>
            )}

            {wsStatus !== "open" && !terminal && (
              <button
                type="button"
                onClick={() => {
                  setWsStatus("connecting");
                  setReconnectNonce((n) => n + 1);
                }}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs text-zinc-200 hover:bg-zinc-800"
              >
                Reconnect live stream
              </button>
            )}
          </div>

          {session && (
            <div className="space-y-3 rounded-xl border border-zinc-800 bg-[#111114] p-5 text-xs">
              <div className="text-xs font-semibold uppercase tracking-wide text-zinc-400">
                Session details
              </div>
              <dl className="space-y-2">
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Provider</dt>
                  <dd className="font-medium text-zinc-200">{PROVIDER_LABELS[session.provider]}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Stage</dt>
                  <dd className="text-zinc-200">{describeStage(session.stage)}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Mode</dt>
                  <dd className="text-zinc-200">{session.dry_run ? "Dry run" : "Live run"}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Attempts</dt>
                  <dd className="tabular-nums text-zinc-200">{session.verification_attempts}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Detected</dt>
                  <dd className="text-right text-zinc-300">{formatDateTime(session.detected_at)}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Expires</dt>
                  <dd className="text-right text-zinc-300">{formatDateTime(session.expires_at)}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Verified</dt>
                  <dd className="text-right text-zinc-300">{formatDateTime(session.verified_at)}</dd>
                </div>
                <div className="flex items-start justify-between gap-3">
                  <dt className="text-zinc-500">Completed</dt>
                  <dd className="text-right text-zinc-300">{formatDateTime(session.completed_at)}</dd>
                </div>
              </dl>

              <div className="border-t border-zinc-800 pt-3">
                <div className="text-zinc-500">Target URL (query stripped)</div>
                <code className="mt-1 block break-all rounded bg-zinc-950 p-2 font-mono text-[11px] text-zinc-300">
                  {session.target_url}
                </code>
              </div>

              {session.filled_fields.length > 0 && (
                <div className="border-t border-zinc-800 pt-3">
                  <div className="text-zinc-500">Pre-filled fields ({session.filled_fields.length})</div>
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {session.filled_fields.map((field) => (
                      <span
                        key={field}
                        className="rounded border border-zinc-800 bg-zinc-950 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400"
                      >
                        {field}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
