"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";

import { PageHeader } from "@/components/PageHeader";
import { StatusBanner } from "@/components/StatusBanner";
import {
  type ImapConfigRead,
  type JobPostingRead,
  type JobSourceType,
  type SourceSubscriptionRead,
  createImapConfigApiV1JobsImapPost,
  createSubscriptionApiV1SubscriptionsPost,
  deleteSubscriptionApiV1SubscriptionsSubscriptionIdDelete,
  listImapConfigsApiV1JobsImapGet,
  listJobsApiV1JobsGet,
  listSubscriptionsApiV1SubscriptionsGet,
  pasteJobApiV1JobsPastePost,
  runPipelineNowApiV1PipelineRunPost,
  syncImapAlertsApiV1JobsImapSyncPost,
  toggleSubscriptionApiV1SubscriptionsSubscriptionIdTogglePatch,
  zImapConfigCreate,
  zPasteJobRequest,
  zSourceSubscriptionCreate,
} from "@/lib/api";
import { JOB_SOURCE_TYPE } from "@/lib/constants";
import { validateWithZod } from "@/lib/validation";

const QUICK_PRESETS: {
  label: string;
  region: string;
  source_type: JobSourceType;
  identifier: string;
  query?: string;
}[] = [
  { label: "India: Technopark", region: "IN", source_type: JOB_SOURCE_TYPE.TECHNOPARK, identifier: "https://technopark.in/job-search", query: "India" },
  { label: "India: Infopark", region: "IN", source_type: JOB_SOURCE_TYPE.INFOPARK, identifier: "https://infopark.in/companies-job", query: "India" },
  { label: "India: Cyberpark", region: "IN", source_type: JOB_SOURCE_TYPE.CYBERPARK, identifier: "https://cyberparks.in/careers/", query: "India" },
  { label: "India: Adzuna", region: "IN", source_type: JOB_SOURCE_TYPE.ADZUNA, identifier: "in", query: "software engineer" },
  { label: "UAE/Gulf: Adzuna", region: "AE", source_type: JOB_SOURCE_TYPE.ADZUNA, identifier: "ae", query: "software engineer" },
  { label: "UAE/Gulf: Jobicy EMEA", region: "GULF", source_type: JOB_SOURCE_TYPE.JOBICY, identifier: "emea" },
  { label: "Thailand/APAC: Jobicy", region: "TH", source_type: JOB_SOURCE_TYPE.JOBICY, identifier: "apac" },
  { label: "Australia: Adzuna", region: "AU", source_type: JOB_SOURCE_TYPE.ADZUNA, identifier: "au", query: "software engineer" },
  { label: "Australia: Jobicy", region: "AU", source_type: JOB_SOURCE_TYPE.JOBICY, identifier: "australia" },
  { label: "New Zealand: Adzuna", region: "NZ", source_type: JOB_SOURCE_TYPE.ADZUNA, identifier: "nz", query: "software engineer" },
  { label: "New Zealand: Jobicy", region: "NZ", source_type: JOB_SOURCE_TYPE.JOBICY, identifier: "new-zealand" },
  { label: "Africa: Adzuna ZA", region: "AF", source_type: JOB_SOURCE_TYPE.ADZUNA, identifier: "za", query: "software engineer" },
  { label: "Africa: Jobicy", region: "AF", source_type: JOB_SOURCE_TYPE.JOBICY, identifier: "africa" },
  { label: "Global: Stripe (GH)", region: "GLOBAL", source_type: JOB_SOURCE_TYPE.GREENHOUSE, identifier: "stripe" },
  { label: "Global: Linear (Ashby)", region: "GLOBAL", source_type: JOB_SOURCE_TYPE.ASHBY, identifier: "linear" },
];

export default function JobsPage() {
  const [jobs, setJobs] = useState<JobPostingRead[]>([]);
  const [subscriptions, setSubscriptions] = useState<SourceSubscriptionRead[]>([]);
  const [imapConfigs, setImapConfigs] = useState<ImapConfigRead[]>([]);

  const [subSourceType, setSubSourceType] = useState<JobSourceType>("greenhouse");
  const [subIdentifier, setSubIdentifier] = useState<string>("");
  const [subQuery, setSubQuery] = useState<string>("");

  const [pasteUrl, setPasteUrl] = useState<string>("");
  const [pasteTitle, setPasteTitle] = useState<string>("");
  const [pasteCompany, setPasteCompany] = useState<string>("");
  const [pasteText, setPasteText] = useState<string>("");

  const [imapHost, setImapHost] = useState<string>("imap.gmail.com");
  const [imapUsername, setImapUsername] = useState<string>("");
  const [imapPassword, setImapPassword] = useState<string>("");
  const [runningPipeline, setRunningPipeline] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const loadJobs = useCallback(async () => {
    const response = await listJobsApiV1JobsGet({ query: { limit: 50 } });
    if (response.data) setJobs(response.data);
  }, []);

  const loadInitialData = useCallback(async () => {
    const [jobsResponse, subsResponse, imapResponse] = await Promise.all([
      listJobsApiV1JobsGet({ query: { limit: 50 } }),
      listSubscriptionsApiV1SubscriptionsGet(),
      listImapConfigsApiV1JobsImapGet(),
    ]);
    if (jobsResponse.data) setJobs(jobsResponse.data);
    if (subsResponse.data) setSubscriptions(subsResponse.data);
    if (imapResponse.data) setImapConfigs(imapResponse.data);
  }, []);

  useEffect(() => {
    void loadInitialData();
  }, [loadInitialData]);

  const addSubscription = async (
    sourceType: JobSourceType,
    identifier: string,
    query: string | null
  ) => {
    setStatusMessage(null);
    const validation = validateWithZod(zSourceSubscriptionCreate, {
      source_type: sourceType,
      identifier,
      query,
      enabled: true,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await createSubscriptionApiV1SubscriptionsPost({ body: validation.data });
    if (response.data) {
      const created = response.data;
      setSubscriptions((previous) => [created, ...previous]);
      setSubIdentifier("");
      setSubQuery("");
      setStatusMessage(`Subscribed to ${created.source_type}: ${created.identifier}`);
    } else {
      setStatusMessage("Failed to create subscription.");
    }
  };

  const handleAddSubscription = async (event: FormEvent) => {
    event.preventDefault();
    await addSubscription(subSourceType, subIdentifier, subQuery.trim() || null);
  };

  const handleToggleSubscription = async (subscriptionId: string) => {
    const response = await toggleSubscriptionApiV1SubscriptionsSubscriptionIdTogglePatch({
      path: { subscription_id: subscriptionId },
    });
    if (response.data) {
      const updated = response.data;
      setSubscriptions((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item))
      );
    }
  };

  const handleDeleteSubscription = async (subscriptionId: string) => {
    await deleteSubscriptionApiV1SubscriptionsSubscriptionIdDelete({
      path: { subscription_id: subscriptionId },
    });
    setSubscriptions((previous) => previous.filter((item) => item.id !== subscriptionId));
  };

  const handleRunPipeline = async () => {
    setStatusMessage(null);
    setRunningPipeline(true);
    try {
      const response = await runPipelineNowApiV1PipelineRunPost();
      if (response.data) {
        const result = response.data;
        setStatusMessage(
          `Synced & processed: ${result.new_jobs_count} new jobs, ${result.matched_count} matched, ${result.drafted_count} drafted.`
        );
        await loadInitialData();
      } else {
        setStatusMessage("Pipeline run failed.");
      }
    } finally {
      setRunningPipeline(false);
    }
  };

  const handlePasteJob = async (event: FormEvent) => {
    event.preventDefault();
    setStatusMessage(null);
    if (!pasteText.trim() && !pasteUrl.trim()) {
      setStatusMessage("Please paste a job description or URL.");
      return;
    }
    const validation = validateWithZod(zPasteJobRequest, {
      url: pasteUrl.trim() || null,
      title: pasteTitle.trim() || null,
      company: pasteCompany.trim() || null,
      raw_text: pasteText,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await pasteJobApiV1JobsPastePost({ body: validation.data });
    if (response.data) {
      const created = response.data;
      setJobs((previous) => [created, ...previous]);
      setPasteUrl("");
      setPasteTitle("");
      setPasteCompany("");
      setPasteText("");
      setStatusMessage(`Added pasted job (${created.apply_method}): ${created.title}`);
    } else {
      setStatusMessage("Failed to add pasted job.");
    }
  };

  const handleAddImapConfig = async (event: FormEvent) => {
    event.preventDefault();
    setStatusMessage(null);
    const validation = validateWithZod(zImapConfigCreate, {
      host: imapHost,
      port: 993,
      username: imapUsername,
      password: imapPassword,
      folder: "INBOX",
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await createImapConfigApiV1JobsImapPost({ body: validation.data });
    if (response.data) {
      const created = response.data;
      setImapConfigs((previous) => [created, ...previous]);
      setImapPassword("");
      setStatusMessage("Saved encrypted IMAP alert config.");
    }
  };

  const handleSyncImap = async () => {
    const response = await syncImapAlertsApiV1JobsImapSyncPost();
    if (response.data) {
      setStatusMessage(
        `IMAP sync: ${response.data.discovered_count} parsed, ${response.data.new_jobs_count} new.`
      );
      await loadJobs();
    } else {
      setStatusMessage("IMAP sync failed. Check host/credentials.");
    }
  };

  return (
    <div className="space-y-8">
      <PageHeader
        title="Automated Sources & Jobs"
        description="Subscribe to job boards once—Celery Beat syncs, matches, drafts, and auto-applies every 15 minutes."
        actions={
          <button
            type="button"
            disabled={runningPipeline}
            onClick={() => void handleRunPipeline()}
            className="rounded-lg bg-sky-600 px-4 py-2 text-sm font-medium text-white hover:bg-sky-500 disabled:opacity-50"
          >
            {runningPipeline ? "Running..." : "Sync & Match All Now"}
          </button>
        }
      />

      <StatusBanner message={statusMessage} />

      <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900/50 p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-white">Recurring Source Subscriptions</h2>
          <div className="flex flex-wrap gap-1.5">
            {QUICK_PRESETS.map((preset) => (
              <button
                key={preset.label}
                type="button"
                onClick={() =>
                  void addSubscription(preset.source_type, preset.identifier, preset.query ?? null)
                }
                className="rounded border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-xs text-zinc-300 hover:border-sky-700 hover:text-white"
              >
                + {preset.label}
              </button>
            ))}
          </div>
        </div>

        <form onSubmit={(event) => void handleAddSubscription(event)} className="grid gap-3 sm:grid-cols-4">
          <select
            value={subSourceType}
            onChange={(event) => setSubSourceType(event.target.value as JobSourceType)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          >
            <option value="technopark">Technopark (India)</option>
            <option value="infopark">Infopark (India)</option>
            <option value="cyberpark">Cyberpark (India)</option>
            <option value="portal">Career Portal URL (Global/Regional)</option>
            <option value="greenhouse">Greenhouse</option>
            <option value="lever">Lever</option>
            <option value="ashby">Ashby</option>
            <option value="remotive">Remotive</option>
            <option value="jobicy">Jobicy (Region/Geo)</option>
            <option value="arbeitnow">Arbeitnow</option>
            <option value="adzuna">Adzuna (Country: in, ae, au, nz, za...)</option>
          </select>
          <input
            type="text"
            value={subIdentifier}
            onChange={(event) => setSubIdentifier(event.target.value)}
            placeholder="Board token, search, or country (e.g. de, us)"
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          />
          <input
            type="text"
            value={subQuery}
            onChange={(event) => setSubQuery(event.target.value)}
            placeholder="Optional query (for Adzuna)"
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white"
          />
          <button
            type="submit"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500"
          >
            Add Subscription
          </button>
        </form>

        {subscriptions.length > 0 && (
          <div className="divide-y divide-slate-800 rounded-lg border border-slate-800 bg-slate-950/60">
            {subscriptions.map((subscription) => (
              <div
                key={subscription.id}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 text-xs"
              >
                <div>
                  <span className="font-semibold uppercase text-sky-300">
                    {subscription.source_type}
                  </span>{" "}
                  <span className="text-white">{subscription.identifier}</span>
                  {subscription.query && (
                    <span className="text-slate-400"> · query: {subscription.query}</span>
                  )}
                  <div className="text-slate-500">
                    Last synced:{" "}
                    {subscription.last_synced_at
                      ? new Date(subscription.last_synced_at).toLocaleString()
                      : "Pending"}{" "}
                    · {subscription.last_job_count} jobs
                    {subscription.last_error && (
                      <span className="text-rose-400">
                        {" "}
                        · Sync issue:{" "}
                        {subscription.last_error.split("For more information check:")[0]?.trim()}
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void handleToggleSubscription(subscription.id)}
                    className={`rounded px-2.5 py-1 font-medium ${
                      subscription.enabled
                        ? "bg-emerald-950 text-emerald-300 border border-emerald-800"
                        : "bg-slate-800 text-slate-400"
                    }`}
                  >
                    {subscription.enabled ? "Enabled" : "Paused"}
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteSubscription(subscription.id)}
                    className="rounded border border-slate-700 px-2.5 py-1 text-rose-400 hover:bg-slate-900"
                  >
                    Remove
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      <div className="grid gap-6 md:grid-cols-2">
        <form
          onSubmit={(event) => void handlePasteJob(event)}
          className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-5"
        >
          <h2 className="text-base font-semibold text-white">Paste a Job Post or Link</h2>
          <div className="grid gap-2 sm:grid-cols-2">
            <input
              type="text"
              value={pasteTitle}
              onChange={(event) => setPasteTitle(event.target.value)}
              placeholder="Title (optional)"
              className="rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
            />
            <input
              type="text"
              value={pasteCompany}
              onChange={(event) => setPasteCompany(event.target.value)}
              placeholder="Company (optional)"
              className="rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
            />
          </div>
          <input
            type="url"
            value={pasteUrl}
            onChange={(event) => setPasteUrl(event.target.value)}
            placeholder="https://... (optional)"
            className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
          />
          <textarea
            rows={3}
            value={pasteText}
            onChange={(event) => setPasteText(event.target.value)}
            placeholder="Paste job description, email address, or application link..."
            className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
          />
          <button
            type="submit"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500"
          >
            Add Pasted Job
          </button>
        </form>

        <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-900/50 p-5">
          <div className="flex items-center justify-between">
            <h2 className="text-base font-semibold text-white">IMAP Job Alert Emails</h2>
            <button
              type="button"
              onClick={() => void handleSyncImap()}
              className="rounded bg-slate-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-700"
            >
              Sync IMAP
            </button>
          </div>
          <form onSubmit={(event) => void handleAddImapConfig(event)} className="space-y-2">
            <input
              type="text"
              value={imapHost}
              onChange={(event) => setImapHost(event.target.value)}
              placeholder="IMAP host"
              className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
            />
            <input
              type="text"
              value={imapUsername}
              onChange={(event) => setImapUsername(event.target.value)}
              placeholder="Email / username"
              className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
            />
            <input
              type="password"
              value={imapPassword}
              onChange={(event) => setImapPassword(event.target.value)}
              placeholder="App password (encrypted at rest)"
              className="w-full rounded border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white"
            />
            <button
              type="submit"
              className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-white hover:bg-slate-700"
            >
              Save IMAP Account
            </button>
          </form>
          <ul className="space-y-1 text-xs text-slate-400">
            {imapConfigs.map((config) => (
              <li key={config.id}>
                {config.username} @ {config.host}:{config.port} ({config.folder})
              </li>
            ))}
          </ul>
        </div>
      </div>

      <div className="space-y-3">
        {jobs.map((job) => (
          <div
            key={job.id}
            className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900/40 p-4"
          >
            <div>
              <div className="font-medium text-white">{job.title}</div>
              <div className="text-xs text-slate-400">
                {job.company} · {job.location} · {job.source} · {job.apply_method}
              </div>
            </div>
            <a
              href={job.url}
              target="_blank"
              rel="noreferrer"
              className="rounded border border-slate-700 px-3 py-1 text-xs text-slate-200 hover:bg-slate-800"
            >
              View Posting
            </a>
          </div>
        ))}
      </div>
    </div>
  );
}
