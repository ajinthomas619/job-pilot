"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { PageHeader } from "@/components/PageHeader";
import { StatusBanner } from "@/components/StatusBanner";
import {
  type AutomationSessionRead,
  type AutomationSessionState,
  listAutomationSessions,
} from "@/lib/api";
import {
  PROVIDER_LABELS,
  SESSION_STATE_BADGE_CLASSES,
  SESSION_STATE_LABELS,
  SESSION_STATE_ORDER,
  describeFailureCategory,
  describeStage,
  extractApiErrorMessage,
  formatDateTime,
  formatRemainingSeconds,
  isSessionTerminal,
  remainingSecondsUntil,
} from "@/lib/captcha";
import { APP_ROUTES } from "@/lib/constants";

const POLL_INTERVAL_MS = 4000;

export default function CaptchaSessionsPage() {
  const [sessions, setSessions] = useState<AutomationSessionRead[]>([]);
  const [activeCount, setActiveCount] = useState<number>(0);
  const [activeOnly, setActiveOnly] = useState<boolean>(true);
  const [stateFilter, setStateFilter] = useState<AutomationSessionState | "all">("all");
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const loadSessions = useCallback(
    async (silent: boolean) => {
      if (silent) setRefreshing(true);
      try {
        const [activeResponse, listResponse] = await Promise.all([
          listAutomationSessions({ query: { active_only: true, limit: 100 } }),
          listAutomationSessions({
            query: {
              active_only: activeOnly,
              limit: 100,
              ...(stateFilter !== "all" ? { state: stateFilter } : {}),
            },
          }),
        ]);
        if (activeResponse.data) {
          setActiveCount(activeResponse.data.length);
        }
        if (listResponse.data) {
          setSessions(listResponse.data);
          setStatusMessage(null);
        } else if (listResponse.error) {
          setStatusMessage(extractApiErrorMessage(listResponse.error, "Could not load sessions."));
        }
      } catch (error) {
        if (!silent) {
          setStatusMessage(error instanceof Error ? error.message : "Could not load sessions.");
        }
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [activeOnly, stateFilter]
  );

  useEffect(() => {
    setLoading(true);
    void loadSessions(false);
  }, [loadSessions]);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(() => {
      if (typeof document === "undefined" || document.visibilityState === "visible") {
        void loadSessions(true);
      }
    }, POLL_INTERVAL_MS);
    return () => clearInterval(timer);
  }, [autoRefresh, loadSessions]);

  useEffect(() => {
    const timer = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const orderedSessions = useMemo(() => {
    const copy = [...sessions];
    copy.sort((a, b) => {
      const aTerminal = isSessionTerminal(a.state) ? 1 : 0;
      const bTerminal = isSessionTerminal(b.state) ? 1 : 0;
      if (aTerminal !== bTerminal) return aTerminal - bTerminal;
      return Date.parse(b.updated_at) - Date.parse(a.updated_at);
    });
    return copy;
  }, [sessions]);

  const shownWaitingCount = sessions.filter((s) => s.state === "waiting_for_captcha").length;
  const shownCompletedCount = sessions.filter((s) => s.state === "completed").length;

  return (
    <div className="space-y-6">
      <PageHeader
        title="CAPTCHA Handoffs"
        description="Human-in-the-loop verification for paused form runs. Challenges are completed only by you — never solved or bypassed by automation."
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-300">
              <input
                type="checkbox"
                checked={autoRefresh}
                onChange={(event) => setAutoRefresh(event.target.checked)}
                className="h-3.5 w-3.5 accent-sky-400"
              />
              Auto-refresh
            </label>
            <button
              type="button"
              disabled={refreshing}
              onClick={() => void loadSessions(false)}
              className="rounded-lg border border-zinc-800 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
            >
              {refreshing ? "Refreshing..." : "Refresh now"}
            </button>
          </div>
        }
      />

      <StatusBanner message={statusMessage} />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-zinc-800/80 bg-[#111114] px-4 py-3.5">
          <div className="text-[11px] font-medium text-zinc-400">Active handoffs (all)</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-amber-300">{activeCount}</div>
        </div>
        <div className="rounded-xl border border-zinc-800/80 bg-[#111114] px-4 py-3.5">
          <div className="text-[11px] font-medium text-zinc-400">Waiting for you (shown)</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-sky-300">
            {shownWaitingCount}
          </div>
        </div>
        <div className="rounded-xl border border-zinc-800/80 bg-[#111114] px-4 py-3.5">
          <div className="text-[11px] font-medium text-zinc-400">Completed (shown)</div>
          <div className="mt-1 text-2xl font-semibold tabular-nums text-emerald-400">
            {shownCompletedCount}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-sky-900/40 bg-sky-950/20 px-4 py-3 text-xs leading-relaxed text-sky-100/80">
        <span className="font-semibold text-sky-200">How handoff works:</span> Automation pauses on
        the exact live page where a challenge appeared. Complete it in the verification console, then
        click <span className="font-medium text-white">Verify &amp; Resume</span>. CAPTCHA disappearance
        alone is never trusted — JobPilot independently checks the form or post-submit confirmation.
        Unverified sessions expire and never auto-resume; cancelled or crashed sessions are marked
        interrupted and never auto-resume.
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-lg border border-zinc-800 bg-zinc-950 p-1">
          <button
            type="button"
            onClick={() => setActiveOnly(true)}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
              activeOnly ? "bg-zinc-800 text-white" : "text-zinc-400 hover:text-zinc-200"
            }`}
          >
            Active only
          </button>
          <button
            type="button"
            onClick={() => setActiveOnly(false)}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
              !activeOnly ? "bg-zinc-800 text-white" : "text-zinc-400 hover:text-zinc-200"
            }`}
          >
            All &amp; recent
          </button>
        </div>

        <label className="flex items-center gap-2 text-xs text-zinc-400">
          State filter
          <select
            value={stateFilter}
            onChange={(event) =>
              setStateFilter(event.target.value as AutomationSessionState | "all")
            }
            className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="all">All states</option>
            {SESSION_STATE_ORDER.map((state) => (
              <option key={state} value={state}>
                {SESSION_STATE_LABELS[state]}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div className="overflow-x-auto rounded-xl border border-zinc-800/80 bg-[#111114]">
        {loading ? (
          <div className="px-6 py-12 text-center text-xs text-zinc-400">Loading sessions...</div>
        ) : orderedSessions.length === 0 ? (
          <div className="space-y-2 px-6 py-12 text-center">
            <p className="text-sm font-medium text-zinc-200">
              {activeOnly ? "No active CAPTCHA handoffs" : "No CAPTCHA sessions match this filter"}
            </p>
            <p className="mx-auto max-w-md text-xs text-zinc-500">
              When form automation encounters an active challenge, it preserves the browser page and
              lists the session here. You can also run a form from the{" "}
              <Link href={APP_ROUTES.PIPELINE} className="text-sky-400 hover:underline">
                pipeline board
              </Link>
              .
            </p>
          </div>
        ) : (
          <table className="min-w-full divide-y divide-zinc-800/80 text-left text-xs">
            <thead className="bg-zinc-950/60 text-[11px] uppercase tracking-wide text-zinc-500">
              <tr>
                <th className="px-4 py-3 font-medium">State</th>
                <th className="px-4 py-3 font-medium">Provider / Stage</th>
                <th className="px-4 py-3 font-medium">Target</th>
                <th className="px-4 py-3 font-medium">Time left</th>
                <th className="px-4 py-3 font-medium">Attempts</th>
                <th className="px-4 py-3 font-medium">Updated</th>
                <th className="px-4 py-3 font-medium" />
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-800/60">
              {orderedSessions.map((item) => {
                const terminal = isSessionTerminal(item.state);
                const remaining = remainingSecondsUntil(item.expires_at, nowMs);
                const failureText = describeFailureCategory(item.failure_category);
                return (
                  <tr key={item.id} className="hover:bg-zinc-900/40">
                    <td className="px-4 py-3 align-top">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-[11px] font-medium ${
                          SESSION_STATE_BADGE_CLASSES[item.state]
                        }`}
                      >
                        {item.state === "waiting_for_captcha" && (
                          <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber-400" />
                        )}
                        {SESSION_STATE_LABELS[item.state]}
                      </span>
                      {failureText && (
                        <p className="mt-1.5 max-w-[240px] text-[11px] text-zinc-500">
                          {failureText}
                        </p>
                      )}
                    </td>
                    <td className="px-4 py-3 align-top">
                      <div className="font-medium text-zinc-200">
                        {PROVIDER_LABELS[item.provider]}
                      </div>
                      <div className="mt-0.5 text-[11px] text-zinc-500">
                        {describeStage(item.stage)}
                        {item.dry_run ? " · dry-run" : ""}
                      </div>
                    </td>
                    <td className="max-w-[260px] px-4 py-3 align-top">
                      <div className="truncate font-mono text-[11px] text-zinc-400" title={item.target_url}>
                        {item.target_url}
                      </div>
                    </td>
                    <td className="px-4 py-3 align-top font-mono tabular-nums">
                      {terminal ? (
                        <span className="text-zinc-600">—</span>
                      ) : (
                        <span className={remaining < 60 ? "text-amber-300" : "text-zinc-200"}>
                          {formatRemainingSeconds(remaining)}
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 align-top tabular-nums text-zinc-300">
                      {item.verification_attempts}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 align-top text-zinc-400">
                      {formatDateTime(item.updated_at)}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-right align-top">
                      <Link
                        href={`/captcha/${item.id}`}
                        className={`font-medium ${
                          terminal
                            ? "text-zinc-300 hover:text-white"
                            : "text-sky-400 hover:text-sky-300"
                        } hover:underline`}
                      >
                        {item.state === "waiting_for_captcha" ? "Solve now →" : "Open →"}
                      </Link>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
