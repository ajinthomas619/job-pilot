import { useState } from "react";

import { VirtualList } from "@/components/VirtualList";
import type { ApplicationRead, PipelineStatus } from "@/lib/api";
import {
  APPLY_METHOD,
  PIPELINE_STATUS,
  hasUnresolvedSubmitAttempt,
} from "@/lib/constants";

const STATUS_BADGE_CLASS: Record<PipelineStatus, string> = {
  discovered: "bg-slate-800 text-slate-300",
  matched: "bg-sky-950 text-sky-300 border border-sky-800",
  drafted: "bg-indigo-950 text-indigo-300 border border-indigo-800",
  needs_input: "bg-amber-950 text-amber-300 border border-amber-800",
  needs_verification: "bg-orange-950 text-orange-300 border border-orange-800",
  queued: "bg-purple-950 text-purple-300 border border-purple-800",
  submitted: "bg-emerald-950 text-emerald-300 border border-emerald-800",
  failed: "bg-rose-950 text-rose-300 border border-rose-800",
  unknown: "bg-zinc-800 text-zinc-300",
};

export function ApplicationTable({
  applications,
  loading,
  onDraftEmail,
  onSendEmail,
  onRunForm,
  onMarkSubmitted,
  onViewLogs,
  onLoadMore,
}: {
  applications: ApplicationRead[];
  loading: boolean;
  onDraftEmail: (applicationId: string) => Promise<void>;
  onSendEmail: (applicationId: string) => Promise<void>;
  onRunForm: (applicationId: string) => Promise<void>;
  onMarkSubmitted: (applicationId: string) => Promise<void>;
  onViewLogs: (applicationId: string) => Promise<void>;
  onLoadMore?: () => void;
}) {
  const [busyAction, setBusyAction] = useState<{ id: string; action: string } | null>(null);

  const runAction = async (
    id: string,
    action: string,
    handler: (applicationId: string) => Promise<void>
  ) => {
    setBusyAction({ id, action });
    try {
      await handler(id);
    } finally {
      setBusyAction(null);
    }
  };

  if (loading && applications.length === 0) {
    return (
      <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-6 text-sm text-zinc-400">
        Loading applications...
      </div>
    );
  }
  if (applications.length === 0) {
    return (
      <div className="rounded-xl border border-zinc-800/80 bg-[#111114] p-6 text-sm text-zinc-400">
        No applications yet. Go to Sources &amp; Jobs or click Run Full Pipeline.
      </div>
    );
  }

  const renderStatusDetails = (application: ApplicationRead) => (
    <>
      <span
        className={`inline-block rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_BADGE_CLASS[application.status]}`}
      >
        {application.status}
      </span>
      {hasUnresolvedSubmitAttempt(application) ? (
        <div className="mt-0.5 truncate text-[10px] font-medium text-orange-300">
          Submit attempted — check portal
        </div>
      ) : (
        application.missing_fields.length > 0 && (
          <div className="mt-0.5 truncate text-[10px] text-amber-300">
            Missing: {application.missing_fields.join(", ")}
          </div>
        )
      )}
    </>
  );

  const renderActionButtons = (application: ApplicationRead) => {
    const isBusy = busyAction?.id === application.id;
    const busyType = isBusy ? busyAction.action : null;

    return (
      <>
        {application.apply_method === APPLY_METHOD.AUTO_EMAIL &&
          application.status !== PIPELINE_STATUS.SUBMITTED &&
          !hasUnresolvedSubmitAttempt(application) && (
            <>
              <button
                type="button"
                disabled={isBusy}
                onClick={() => void runAction(application.id, "draft", onDraftEmail)}
                className="whitespace-nowrap rounded bg-indigo-700 px-2 py-1 text-xs font-medium text-white hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {busyType === "draft" ? "Drafting..." : "Draft"}
              </button>
              {application.status === PIPELINE_STATUS.DRAFTED && (
                <button
                  type="button"
                  disabled={isBusy}
                  onClick={() => void runAction(application.id, "send", onSendEmail)}
                  className="whitespace-nowrap rounded bg-sky-700 px-2 py-1 text-xs font-medium text-white hover:bg-sky-600 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {busyType === "send" ? "Sending..." : "Send"}
                </button>
              )}
            </>
          )}
        {application.apply_method !== APPLY_METHOD.AUTO_EMAIL &&
          application.status !== PIPELINE_STATUS.SUBMITTED && (
            <button
              type="button"
              disabled={
                isBusy ||
                (application.apply_method !== APPLY_METHOD.MANUAL &&
                  hasUnresolvedSubmitAttempt(application))
              }
              title={
                application.apply_method !== APPLY_METHOD.MANUAL &&
                hasUnresolvedSubmitAttempt(application)
                  ? "Submit was already attempted and is unconfirmed. Open Inspect to resolve before retrying."
                  : undefined
              }
              onClick={() => void runAction(application.id, "form", onRunForm)}
              className="whitespace-nowrap rounded bg-indigo-700 px-2 py-1 text-xs font-medium text-white hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {busyType === "form"
                ? "Running..."
                : application.apply_method === APPLY_METHOD.MANUAL
                  ? "Prepare"
                  : "Fill"}
            </button>
          )}
        {application.job?.url && (
          <a
            href={application.job.url}
            target="_blank"
            rel="noreferrer"
            className="whitespace-nowrap rounded border border-zinc-700 px-2 py-1 text-xs text-zinc-200 hover:bg-zinc-800"
          >
            Open
          </a>
        )}
        {application.status !== PIPELINE_STATUS.SUBMITTED && (
          <button
            type="button"
            disabled={isBusy}
            title="Manually mark as applied (does not send email or submit form)"
            onClick={() => void runAction(application.id, "mark", onMarkSubmitted)}
            className="whitespace-nowrap rounded border border-zinc-700 px-2 py-1 text-xs font-medium text-zinc-300 hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {busyType === "mark" ? "Saving..." : "Mark Applied"}
          </button>
        )}
        <button
          type="button"
          onClick={() => void onViewLogs(application.id)}
          className="whitespace-nowrap rounded border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800"
        >
          Inspect
        </button>
      </>
    );
  };

  return (
    <div className="rounded-xl border border-zinc-800/80 bg-[#111114]">
      {/* Mobile / narrow viewport card layout */}
      <div className="max-h-[600px] space-y-3 overflow-y-auto p-3 md:hidden">
        {applications.map((application) => (
          <div
            key={application.id}
            className="space-y-2.5 rounded-lg border border-zinc-800/80 bg-zinc-950/70 p-3 text-sm"
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="truncate font-medium text-white">
                  {application.job?.title ?? "Untitled Role"}
                </div>
                <div className="truncate text-xs text-zinc-400">
                  {application.job?.company ?? "Unknown"} · {application.job?.location ?? ""}
                </div>
              </div>
              <span className="shrink-0 font-mono text-xs text-sky-400 tabular-nums">
                {application.match_score !== null
                  ? `${Math.round(application.match_score * 100)}%`
                  : "—"}
              </span>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded bg-zinc-900 px-1.5 py-0.5 font-mono text-zinc-400">
                {application.apply_method}
              </span>
              {renderStatusDetails(application)}
            </div>
            <div className="flex flex-wrap items-center gap-1.5 pt-1">
              {renderActionButtons(application)}
            </div>
          </div>
        ))}
        {onLoadMore && applications.length >= 200 && (
          <button
            type="button"
            onClick={onLoadMore}
            className="w-full rounded-lg border border-zinc-800 py-2 text-xs text-zinc-300 hover:bg-zinc-900"
          >
            Load more
          </button>
        )}
      </div>

      {/* Desktop horizontal-scrollable table layout */}
      <div className="hidden overflow-x-auto md:block">
        <div className="min-w-[960px]">
          <div className="grid grid-cols-12 border-b border-zinc-800 bg-zinc-900/70 px-4 py-3 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            <div className="col-span-4">Role &amp; Company</div>
            <div className="col-span-1">Method</div>
            <div className="col-span-1">Score</div>
            <div className="col-span-2">Status</div>
            <div className="col-span-4 text-right">Actions</div>
          </div>

          <VirtualList
            items={applications}
            itemHeight={72}
            viewportHeight={560}
            getKey={(application) => application.id}
            onEndReached={onLoadMore}
            renderItem={(application) => (
              <div className="grid h-[72px] grid-cols-12 items-center border-b border-zinc-800/60 px-4 text-sm hover:bg-zinc-900/40">
                <div className="col-span-4 min-w-0 pr-3">
                  <div className="truncate font-medium text-white">
                    {application.job?.title ?? "Untitled Role"}
                  </div>
                  <div className="truncate text-xs text-zinc-400">
                    {application.job?.company ?? "Unknown"} · {application.job?.location ?? ""}
                  </div>
                </div>
                <div className="col-span-1 truncate pr-2 font-mono text-xs text-zinc-300">
                  {application.apply_method}
                </div>
                <div className="col-span-1 font-mono text-xs text-zinc-300 tabular-nums">
                  {application.match_score !== null
                    ? `${Math.round(application.match_score * 100)}%`
                    : "—"}
                </div>
                <div className="col-span-2 min-w-0 pr-2">{renderStatusDetails(application)}</div>
                <div className="col-span-4 flex flex-wrap items-center justify-end gap-1.5">
                  {renderActionButtons(application)}
                </div>
              </div>
            )}
          />
        </div>
      </div>
    </div>
  );
}
