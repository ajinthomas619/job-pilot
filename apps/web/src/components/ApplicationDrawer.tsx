"use client";

import { useEffect, useState } from "react";

import {
  type ApplicationLogRead,
  type ApplicationRead,
  type EmailTemplateRead,
  getApplicationProofApiV1ApplicationsApplicationIdProofGet,
} from "@/lib/api";

export function ApplicationDrawer({
  application,
  logs,
  templates,
  onDraftEmail,
  onSaveNotes,
  onClose,
}: {
  application: ApplicationRead;
  logs: ApplicationLogRead[];
  templates: EmailTemplateRead[];
  onDraftEmail: (applicationId: string, templateId?: string, autoPick?: boolean) => Promise<void>;
  onSaveNotes: (applicationId: string, notes: string, followUpAt: string | null) => Promise<void>;
  onClose: () => void;
}) {
  const [selectedTemplateMode, setSelectedTemplateMode] = useState<string>("auto");
  const [notes, setNotes] = useState<string>(application.notes);
  const [followUpDate, setFollowUpDate] = useState<string>(
    application.follow_up_at ? application.follow_up_at.slice(0, 10) : ""
  );
  const [proofUrl, setProofUrl] = useState<string | null>(null);
  const [proofError, setProofError] = useState<string | null>(null);

  const answersMap = new Map(application.prepared_answers.map((item) => [item.key, item.value]));
  const hasProofScreenshot = answersMap.has("submission_proof_screenshot_key");
  const submissionMode =
    answersMap.get("submission_mode") ??
    (logs.some((entry) => entry.detail.includes("dev_mode=True")) ? "simulated_dev_mode" : null);
  const submissionUrl = answersMap.get("submission_final_url");
  const submissionConfirmation = answersMap.get("submission_confirmation");
  const submissionFilledFields = answersMap.get("submission_filled_fields");

  useEffect(() => {
    if (!hasProofScreenshot) {
      setProofUrl(null);
      setProofError(null);
      return;
    }

    let active = true;
    let objectUrl: string | null = null;

    void (async () => {
      try {
        const res = await getApplicationProofApiV1ApplicationsApplicationIdProofGet({
          path: { application_id: application.id },
          parseAs: "blob",
        });
        if (!active) return;
        if (res.data instanceof Blob) {
          objectUrl = URL.createObjectURL(res.data);
          setProofUrl(objectUrl);
          setProofError(null);
        } else {
          setProofError("Could not load proof screenshot.");
        }
      } catch {
        if (active) {
          setProofError("Could not load proof screenshot.");
        }
      }
    })();

    return () => {
      active = false;
      if (objectUrl) {
        URL.revokeObjectURL(objectUrl);
      }
    };
  }, [application.id, hasProofScreenshot]);

  return (
    <div className="fixed inset-y-0 right-0 z-50 w-full max-w-lg overflow-y-auto border-l border-slate-800 bg-slate-950 p-6 shadow-2xl">
      <div className="flex items-start justify-between border-b border-slate-800 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-white">
            {application.job?.title ?? "Application"}
          </h2>
          <p className="text-xs text-slate-400">
            {application.job?.company} · {application.job?.location} · {application.apply_method}
          </p>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800"
        >
          Close
        </button>
      </div>

      <div className="mt-5 space-y-5 text-sm">
        {(application.status === "submitted" ||
          submissionMode ||
          hasProofScreenshot ||
          submissionConfirmation) && (
          <section className="space-y-2 rounded-lg border border-slate-800 bg-slate-900/50 p-4">
            <div className="flex items-center justify-between">
              <span className="text-xs font-semibold uppercase text-slate-400">
                Submission Verification &amp; Proof
              </span>
              {submissionMode === "simulated_dev_mode" ? (
                <span className="rounded bg-amber-500/20 px-2 py-0.5 text-[11px] font-medium text-amber-300">
                  Simulated (Dev Mode — not sent)
                </span>
              ) : submissionMode === "live_gmail_oauth" ? (
                <span className="rounded bg-emerald-500/20 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                  Sent via Gmail OAuth
                </span>
              ) : submissionMode === "live_smtp" ? (
                <span className="rounded bg-emerald-500/20 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                  Sent via SMTP
                </span>
              ) : submissionMode === "live_browser" ? (
                <span className="rounded bg-emerald-500/20 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                  Submitted via Browser Form
                </span>
              ) : submissionMode === "dry_run" ? (
                <span className="rounded bg-sky-500/20 px-2 py-0.5 text-[11px] font-medium text-sky-300">
                  Dry-Run Only
                </span>
              ) : submissionMode === "manual_user_marked" ? (
                <span className="rounded bg-slate-700/80 px-2 py-0.5 text-[11px] font-medium text-slate-200">
                  Manually Marked Applied
                </span>
              ) : (
                <span className="rounded bg-slate-700/60 px-2 py-0.5 text-[11px] font-medium text-slate-300">
                  No Automated Proof
                </span>
              )}
            </div>

            {submissionConfirmation && (
              <p className="text-xs text-slate-300">
                <span className="text-slate-400">Result:</span> {submissionConfirmation}
              </p>
            )}
            {submissionUrl && (
              <p className="truncate text-xs text-slate-300">
                <span className="text-slate-400">Final URL:</span>{" "}
                <a
                  href={submissionUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="text-sky-400 underline"
                >
                  {submissionUrl}
                </a>
              </p>
            )}
            {submissionFilledFields && (
              <p className="text-xs text-slate-300">
                <span className="text-slate-400">Filled fields:</span> {submissionFilledFields}
              </p>
            )}
            {proofUrl && (
              <div className="mt-2">
                <a href={proofUrl} target="_blank" rel="noreferrer" className="block">
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img
                    src={proofUrl}
                    alt="Post-submission proof screenshot"
                    className="max-h-64 w-full rounded border border-slate-700 object-contain"
                  />
                </a>
              </div>
            )}
            {proofError && <p className="text-xs text-rose-300">{proofError}</p>}
          </section>
        )}

        <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
          <div className="text-xs font-semibold uppercase text-slate-400">Match Breakdown</div>
          <div className="mt-2 flex gap-4 text-xs text-slate-200">
            <span>
              Overall:{" "}
              {application.match_score !== null
                ? `${Math.round(application.match_score * 100)}%`
                : "—"}
            </span>
            <span>
              LLM Rank:{" "}
              {application.llm_rank_score !== null
                ? `${Math.round(application.llm_rank_score * 100)}%`
                : "—"}
            </span>
            <span>Hard Filters: {application.filter_passed ? "Passed" : "Failed"}</span>
          </div>
          {application.llm_rank_reason && (
            <p className="mt-2 text-xs text-slate-300">{application.llm_rank_reason}</p>
          )}
          {application.filter_reasons.length > 0 && (
            <p className="mt-1 text-xs text-rose-300">
              Filter reasons: {application.filter_reasons.join(", ")}
            </p>
          )}
        </section>

        <section className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/50 p-4">
          <div className="text-xs font-semibold uppercase text-slate-400">
            Email Template Selection
          </div>
          <div className="flex flex-col gap-2 sm:flex-row">
            <select
              value={selectedTemplateMode}
              onChange={(event) => setSelectedTemplateMode(event.target.value)}
              className="flex-1 rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white"
            >
              <option value="auto">Auto-Pick Best Match for Job Description</option>
              <option value="default">Use Default Template</option>
              {templates.map((tpl) => (
                <option key={tpl.id} value={tpl.id}>
                  {tpl.name} {tpl.is_default ? "(Default)" : "(Optional)"}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => {
                if (selectedTemplateMode === "auto") {
                  void onDraftEmail(application.id, undefined, true);
                } else if (selectedTemplateMode === "default") {
                  void onDraftEmail(application.id, undefined, false);
                } else {
                  void onDraftEmail(application.id, selectedTemplateMode, false);
                }
              }}
              className="rounded bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
            >
              Draft / Re-draft Email
            </button>
          </div>
        </section>

        {application.prepared_answers.length > 0 && (
          <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
            <div className="text-xs font-semibold uppercase text-slate-400">
              Prepared Draft &amp; Answers
            </div>
            <div className="mt-2 space-y-2 text-xs">
              {application.prepared_answers.map((item) => (
                <div key={item.key}>
                  <div className="font-mono text-sky-300">{item.key}</div>
                  <pre className="mt-0.5 whitespace-pre-wrap text-slate-300">{item.value}</pre>
                </div>
              ))}
            </div>
          </section>
        )}

        <section className="space-y-3 rounded-lg border border-slate-800 bg-slate-900/50 p-4">
          <div className="text-xs font-semibold uppercase text-slate-400">
            Follow-up &amp; Notes
          </div>
          <label className="block text-xs text-slate-300">
            Follow-up Date
            <input
              type="date"
              value={followUpDate}
              onChange={(event) => setFollowUpDate(event.target.value)}
              className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
            />
          </label>
          <label className="block text-xs text-slate-300">
            Notes
            <textarea
              rows={3}
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
              className="mt-1 w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-white"
            />
          </label>
          <button
            type="button"
            onClick={() =>
              void onSaveNotes(
                application.id,
                notes,
                followUpDate ? `${followUpDate}T09:00:00Z` : null
              )
            }
            className="rounded bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
          >
            Save Tracker Details
          </button>
        </section>

        {application.job?.description && (
          <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
            <div className="text-xs font-semibold uppercase text-slate-400">Job Description</div>
            <p className="mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap text-xs text-slate-300">
              {application.job.description}
            </p>
          </section>
        )}

        <section className="rounded-lg border border-slate-800 bg-slate-900/50 p-4">
          <div className="text-xs font-semibold uppercase text-slate-400">Execution Logs</div>
          {logs.length === 0 ? (
            <p className="mt-2 text-xs text-slate-500">No logs recorded.</p>
          ) : (
            <ul className="mt-2 space-y-1.5 text-xs">
              {logs.map((entry) => (
                <li key={entry.id} className="text-slate-300">
                  <span className="font-mono text-slate-500">[{entry.level}]</span>{" "}
                  <span className="font-medium text-sky-300">{entry.event}</span>: {entry.detail}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
