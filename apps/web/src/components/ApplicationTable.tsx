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

  return (
    <div className="overflow-hidden rounded-xl border border-zinc-800/80 bg-[#111114]">
      <div className="grid grid-cols-12 border-b border-zinc-800 bg-zinc-900/70 px-4 py-3 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
        <div className="col-span-4">Role &amp; Company</div>
        <div className="col-span-2">Method</div>
        <div className="col-span-1">Score</div>
        <div className="col-span-2">Status</div>
        <div className="col-span-3 text-right">Actions</div>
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
            <div className="col-span-2 font-mono text-xs text-zinc-300">
              {application.apply_method}
            </div>
            <div className="col-span-1 font-mono text-xs text-zinc-300 tabular-nums">
              {application.match_score !== null
                ? `${Math.round(application.match_score * 100)}%`
                : "—"}
            </div>
            <div className="col-span-2 min-w-0 pr-2">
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
            </div>
            <div className="col-span-3 flex items-center justify-end gap-1.5">
              {application.apply_method === APPLY_METHOD.AUTO_EMAIL &&
                application.status !== PIPELINE_STATUS.SUBMITTED &&
                !hasUnresolvedSubmitAttempt(application) && (
                  <>
                    <button
                      type="button"
                      onClick={() => void onDraftEmail(application.id)}
                      className="rounded bg-indigo-700 px-2 py-1 text-xs font-medium text-white hover:bg-indigo-600"
                    >
                      Draft
                    </button>
                    {application.status === PIPELINE_STATUS.DRAFTED && (
                      <button
                        type="button"
                        onClick={() => void onSendEmail(application.id)}
                        className="rounded bg-sky-700 px-2 py-1 text-xs font-medium text-white hover:bg-sky-600"
                      >
                        Send
                      </button>
                    )}
                  </>
                )}
              {application.apply_method !== APPLY_METHOD.AUTO_EMAIL &&
                application.status !== PIPELINE_STATUS.SUBMITTED && (
                  <button
                    type="button"
                    disabled={
                      application.apply_method !== APPLY_METHOD.MANUAL &&
                      hasUnresolvedSubmitAttempt(application)
                    }
                    title={
                      application.apply_method !== APPLY_METHOD.MANUAL &&
                      hasUnresolvedSubmitAttempt(application)
                        ? "Submit was already attempted and is unconfirmed. Open Inspect to resolve before retrying."
                        : undefined
                    }
                    onClick={() => void onRunForm(application.id)}
                    className="rounded bg-indigo-700 px-2 py-1 text-xs font-medium text-white hover:bg-indigo-600 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    {application.apply_method === APPLY_METHOD.MANUAL ? "Prepare" : "Fill"}
                  </button>
                )}
              {application.job?.url && (
                <a
                  href={application.job.url}
                  target="_blank"
                  rel="noreferrer"
                  className="rounded border border-zinc-700 px-2 py-1 text-xs text-zinc-200 hover:bg-zinc-800"
                >
                  Open
                </a>
              )}
              {application.status !== PIPELINE_STATUS.SUBMITTED && (
                <button
                  type="button"
                  title="Manually mark as applied (does not send email or submit form)"
                  onClick={() => void onMarkSubmitted(application.id)}
                  className="rounded border border-zinc-700 px-2 py-1 text-xs font-medium text-zinc-300 hover:bg-zinc-800"
                >
                  Mark Applied
                </button>
              )}
              <button
                type="button"
                onClick={() => void onViewLogs(application.id)}
                className="rounded border border-zinc-700 px-2 py-1 text-xs text-zinc-300 hover:bg-zinc-800"
              >
                Inspect
              </button>
            </div>
          </div>
        )}
      />
    </div>
  );
}
