"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { ApplicationBoard } from "@/components/ApplicationBoard";
import { ApplicationDrawer } from "@/components/ApplicationDrawer";
import { ApplicationTable } from "@/components/ApplicationTable";
import { PageHeader } from "@/components/PageHeader";
import { StatusBanner } from "@/components/StatusBanner";
import {
  type ApplicationLogRead,
  type ApplicationRead,
  type ApplicationSortBy,
  type ApplyMethod,
  type DashboardSummary,
  type EmailTemplateRead,
  type JobSourceType,
  type PipelineStatus,
  type RemoteType,
  type RoleCategory,
  type RoleDomain,
  type SubmitAttemptResolution,
  draftApplicationEmailApiV1ApplicationsApplicationIdDraftEmailPost,
  getApplicationLogsApiV1ApplicationsApplicationIdLogsGet,
  getDashboardSummaryApiV1DashboardSummaryGet,
  listApplicationsApiV1ApplicationsGet,
  listTemplatesApiV1TemplatesGet,
  resolveSubmitAttemptApiV1ApplicationsApplicationIdSubmitAttemptResolutionPost,
  runApplicationFormApiV1ApplicationsApplicationIdRunFormPost,
  runMatchingApiV1ApplicationsMatchPost,
  runPipelineNowApiV1PipelineRunPost,
  sendApplicationEmailApiV1ApplicationsApplicationIdSendEmailPost,
  triggerAutoApplyApiV1ApplicationsAutoApplyPost,
  updateApplicationApiV1ApplicationsApplicationIdPatch,
  zAutoApplyRequest,
  zRunMatchingRequest,
} from "@/lib/api";
import { PIPELINE_STATUS } from "@/lib/constants";
import { extractApiErrorMessage } from "@/lib/captcha";
import { validateWithZod } from "@/lib/validation";

const PAGE_SIZE = 200;

const TECH_CATEGORY_OPTIONS: ReadonlyArray<{ value: RoleCategory; label: string }> = [
  { value: "backend", label: "Backend" },
  { value: "full_stack", label: "Full Stack" },
  { value: "frontend", label: "Frontend" },
  { value: "mobile", label: "Mobile (iOS/Android)" },
  { value: "devops_cloud", label: "DevOps / Cloud / SRE" },
  { value: "qa_testing", label: "QA / Test Automation" },
  { value: "data_ai_ml", label: "Data / AI / ML" },
  { value: "security", label: "Cybersecurity" },
  { value: "architecture_lead", label: "Architect / Tech Lead" },
  { value: "design_ux", label: "UI / UX Design" },
  { value: "product_management", label: "Product Management" },
  { value: "it_support", label: "IT Support / Network" },
];

const NON_TECH_CATEGORY_OPTIONS: ReadonlyArray<{ value: RoleCategory; label: string }> = [
  { value: "sales_bd", label: "Sales & Business Dev" },
  { value: "marketing", label: "Marketing & Growth" },
  { value: "operations", label: "Operations & Admin" },
  { value: "finance_accounting", label: "Finance & Accounting" },
  { value: "hr_recruiting", label: "HR & Recruiting" },
  { value: "customer_support", label: "Customer Support / Success" },
  { value: "legal_compliance", label: "Legal & Compliance" },
  { value: "content_writing", label: "Content & Technical Writing" },
  { value: "healthcare_research", label: "Healthcare & Clinical" },
  { value: "education_training", label: "Education & Training" },
];

export default function DashboardPage() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [applications, setApplications] = useState<ApplicationRead[]>([]);
  const [templates, setTemplates] = useState<EmailTemplateRead[]>([]);
  const [hasMore, setHasMore] = useState<boolean>(false);
  const [loadingMore, setLoadingMore] = useState<boolean>(false);
  const [selectedLogs, setSelectedLogs] = useState<ApplicationLogRead[]>([]);
  const [selectedApplication, setSelectedApplication] = useState<ApplicationRead | null>(null);
  const [statusFilter, setStatusFilter] = useState<PipelineStatus | "all">("all");
  const [applyMethodFilter, setApplyMethodFilter] = useState<ApplyMethod | "all">("all");
  const [remoteTypeFilter, setRemoteTypeFilter] = useState<RemoteType | "all">("all");
  const [roleDomainFilter, setRoleDomainFilter] = useState<RoleDomain | "all">("all");
  const [roleCategoryFilter, setRoleCategoryFilter] = useState<RoleCategory | "all">("all");
  const [sourceFilter, setSourceFilter] = useState<JobSourceType | "all">("all");
  const [minScoreFilter, setMinScoreFilter] = useState<"all" | "0.7" | "0.4" | "0.2">("all");
  const [sortBy, setSortBy] = useState<ApplicationSortBy>("score_desc");
  const [passedOnly, setPassedOnly] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [debouncedSearchQuery, setDebouncedSearchQuery] = useState<string>("");
  const [viewMode, setViewMode] = useState<"board" | "table">("board");
  const [loading, setLoading] = useState<boolean>(true);
  const [isRefreshing, setIsRefreshing] = useState<boolean>(false);
  const [runningPipeline, setRunningPipeline] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [captchaNotice, setCaptchaNotice] = useState<{
    applicationId: string;
    sessionId: string;
  } | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearchQuery(searchQuery);
    }, 350);
    return () => clearTimeout(timer);
  }, [searchQuery]);

  const buildFilterQuery = useCallback(
    (offsetValue: number) => ({
      limit: PAGE_SIZE,
      offset: offsetValue,
      ...(statusFilter === "all" ? {} : { status: statusFilter }),
      ...(applyMethodFilter === "all" ? {} : { apply_method: applyMethodFilter }),
      ...(remoteTypeFilter === "all" ? {} : { remote_type: remoteTypeFilter }),
      ...(roleDomainFilter === "all" ? {} : { role_domain: roleDomainFilter }),
      ...(roleCategoryFilter === "all" ? {} : { role_category: roleCategoryFilter }),
      ...(sourceFilter === "all" ? {} : { source: sourceFilter }),
      ...(minScoreFilter === "all" ? {} : { min_score: Number(minScoreFilter) }),
      sort_by: sortBy,
      ...(passedOnly ? { passed_only: true } : {}),
      ...(debouncedSearchQuery.trim() ? { search: debouncedSearchQuery.trim() } : {}),
    }),
    [
      statusFilter,
      applyMethodFilter,
      remoteTypeFilter,
      roleDomainFilter,
      roleCategoryFilter,
      sourceFilter,
      minScoreFilter,
      sortBy,
      passedOnly,
      debouncedSearchQuery,
    ]
  );

  const loadDashboard = useCallback(async () => {
    setIsRefreshing(true);
    try {
      const [summaryResponse, applicationsResponse, templatesResponse] = await Promise.all([
        getDashboardSummaryApiV1DashboardSummaryGet(),
        listApplicationsApiV1ApplicationsGet({
          query: buildFilterQuery(0),
        }),
        listTemplatesApiV1TemplatesGet(),
      ]);
      if (summaryResponse.data) setSummary(summaryResponse.data);
      if (templatesResponse.data) setTemplates(templatesResponse.data);
      if (applicationsResponse.data) {
        const list = applicationsResponse.data;
        setApplications(list);
        setSelectedApplication((prev) =>
          prev ? (list.find((item) => item.id === prev.id) ?? prev) : null
        );
        setHasMore(list.length === PAGE_SIZE);
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to load dashboard");
    } finally {
      setLoading(false);
      setIsRefreshing(false);
    }
  }, [buildFilterQuery]);

  const handleLoadMore = useCallback(async () => {
    if (!hasMore || loadingMore || isRefreshing) return;
    setLoadingMore(true);
    try {
      const response = await listApplicationsApiV1ApplicationsGet({
        query: buildFilterQuery(applications.length),
      });
      if (response.data) {
        const nextBatch = response.data;
        setApplications((previous) => [...previous, ...nextBatch]);
        setHasMore(nextBatch.length === PAGE_SIZE);
      } else {
        setStatusMessage("Failed to load additional applications.");
      }
    } catch (error) {
      setStatusMessage(
        error instanceof Error ? error.message : "Failed to load additional applications."
      );
    } finally {
      setLoadingMore(false);
    }
  }, [hasMore, loadingMore, isRefreshing, applications.length, buildFilterQuery]);

  useEffect(() => {
    void loadDashboard();
  }, [loadDashboard]);

  const filteredApplications = useMemo(() => {
    const query = debouncedSearchQuery.trim().toLowerCase();
    if (!query) return applications;
    return applications.filter((item) => {
      const haystack = `${item.job?.title ?? ""} ${item.job?.company ?? ""} ${item.job?.location ?? ""}`.toLowerCase();
      return haystack.includes(query);
    });
  }, [applications, debouncedSearchQuery]);

  const classificationCounts = useMemo(() => {
    let tech = 0;
    let nonTech = 0;
    let remote = 0;
    let hybrid = 0;
    let onsite = 0;
    let strongMatch = 0;
    for (const app of filteredApplications) {
      if (app.job?.role_domain === "tech") tech += 1;
      else if (app.job?.role_domain === "non_tech") nonTech += 1;
      if (app.job?.remote_type === "remote") remote += 1;
      else if (app.job?.remote_type === "hybrid") hybrid += 1;
      else if (app.job?.remote_type === "onsite") onsite += 1;
      if ((app.match_score ?? 0) >= 0.7) strongMatch += 1;
    }
    return { tech, nonTech, remote, hybrid, onsite, strongMatch };
  }, [filteredApplications]);

  const handleResetFilters = () => {
    setSearchQuery("");
    setDebouncedSearchQuery("");
    setStatusFilter("all");
    setApplyMethodFilter("all");
    setRemoteTypeFilter("all");
    setRoleDomainFilter("all");
    setRoleCategoryFilter("all");
    setSourceFilter("all");
    setMinScoreFilter("all");
    setPassedOnly(false);
  };

  const handleRunFullPipeline = async () => {
    setStatusMessage(null);
    setRunningPipeline(true);
    try {
      const response = await runPipelineNowApiV1PipelineRunPost();
      if (response.data) {
        const result = response.data;
        setStatusMessage(
          `Pipeline complete: ${result.new_jobs_count} new jobs, ${result.matched_count} matched, ${result.drafted_count} drafted, ${result.auto_submitted_count} auto-submitted.`
        );
        await loadDashboard();
      } else {
        setStatusMessage("Pipeline run failed.");
      }
    } finally {
      setRunningPipeline(false);
    }
  };

  const handleRunMatching = async () => {
    setStatusMessage(null);
    const validation = validateWithZod(zRunMatchingRequest, { min_score: 0.35 });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await runMatchingApiV1ApplicationsMatchPost({ body: validation.data });
    if (response.data) {
      setStatusMessage(
        `Evaluated ${response.data.evaluated_count}: ${response.data.matched_count} matched, ${response.data.filtered_out_count} filtered out.`
      );
      await loadDashboard();
    }
  };

  const handleAutoApply = async () => {
    setStatusMessage(null);
    const validation = validateWithZod(zAutoApplyRequest, { min_score: 0.7 });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await triggerAutoApplyApiV1ApplicationsAutoApplyPost({ body: validation.data });
    if (response.data) {
      setStatusMessage(
        `Auto-Apply checked ${response.data.checked_count}: ${response.data.submitted_count} submitted, ${response.data.queued_for_review_count} queued for review.`
      );
      await loadDashboard();
    }
  };

  const handleMarkSubmitted = async (applicationId: string) => {
    const response = await updateApplicationApiV1ApplicationsApplicationIdPatch({
      path: { application_id: applicationId },
      body: { status: PIPELINE_STATUS.SUBMITTED },
    });
    if (response.data) {
      const updated = response.data;
      setSelectedApplication((prev) => (prev?.id === updated.id ? updated : prev));
      setApplications((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setStatusMessage("Marked application as submitted.");
      await loadDashboard();
    } else if (response.error) {
      setStatusMessage(extractApiErrorMessage(response.error, "Could not mark as applied."));
    }
  };

  const handleResolveSubmitAttempt = async (
    applicationId: string,
    resolution: SubmitAttemptResolution
  ) => {
    const response = await resolveSubmitAttemptApiV1ApplicationsApplicationIdSubmitAttemptResolutionPost({
      path: { application_id: applicationId },
      body: { resolution },
    });
    if (response.data) {
      const updated = response.data;
      setSelectedApplication((prev) => (prev?.id === updated.id ? updated : prev));
      setApplications((prev) => prev.map((item) => (item.id === updated.id ? updated : item)));
      setStatusMessage(
        resolution === "submitted"
          ? "Confirmed as submitted on the employer side — marked as applied."
          : "Marked as not submitted — submit-attempt flag cleared, retry is now allowed."
      );
      await loadDashboard();
      const logsResponse = await getApplicationLogsApiV1ApplicationsApplicationIdLogsGet({
        path: { application_id: applicationId },
      });
      if (logsResponse.data) setSelectedLogs(logsResponse.data);
    } else {
      setStatusMessage(
        extractApiErrorMessage(response.error, "Could not resolve submit attempt.")
      );
    }
  };

  const handleDraftEmail = async (
    applicationId: string,
    templateId?: string,
    autoPick?: boolean
  ) => {
    try {
      const response = await draftApplicationEmailApiV1ApplicationsApplicationIdDraftEmailPost({
        path: { application_id: applicationId },
        body: {
          template_id: templateId ?? null,
          auto_pick_template: autoPick ?? (templateId === undefined),
        },
      });
      if (response.data) {
        const pickedLabel = response.data.selected_template_name
          ? ` using "${response.data.selected_template_name}"`
          : "";
        const reasonSuffix = response.data.selection_reason
          ? ` (${response.data.selection_reason})`
          : "";
        setStatusMessage(
          response.data.missing_fields.length > 0
            ? `Needs input: ${response.data.missing_fields.join(", ")}`
            : `Drafted email${pickedLabel}${reasonSuffix}: ${response.data.subject}`
        );
        await loadDashboard();
      } else {
        setStatusMessage("Could not draft email for this application.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to draft email.");
    }
  };

  const handleSendEmail = async (applicationId: string) => {
    try {
      const response = await sendApplicationEmailApiV1ApplicationsApplicationIdSendEmailPost({
        path: { application_id: applicationId },
      });
      if (response.data) {
        setStatusMessage(response.data.message);
        await loadDashboard();
      } else if (response.error) {
        const errObj = response.error as unknown;
        const detail =
          typeof errObj === "object" &&
          errObj !== null &&
          "detail" in errObj &&
          typeof (errObj as { detail?: unknown }).detail === "string"
            ? (errObj as { detail: string }).detail
            : "Could not send email (ensure draft and recipient email are present).";
        setStatusMessage(detail);
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to send email.");
    }
  };

  const handleRunForm = async (applicationId: string) => {
    try {
      const response = await runApplicationFormApiV1ApplicationsApplicationIdRunFormPost({
        path: { application_id: applicationId },
      });
      if (response.data) {
        setStatusMessage(response.data.message);
        if (response.data.captcha_session_id) {
          setCaptchaNotice({
            applicationId,
            sessionId: response.data.captcha_session_id,
          });
        }
        await loadDashboard();
        if (selectedApplication?.id === applicationId) {
          const logsResponse = await getApplicationLogsApiV1ApplicationsApplicationIdLogsGet({
            path: { application_id: applicationId },
          });
          if (logsResponse.data) setSelectedLogs(logsResponse.data);
        }
      } else if (response.error) {
        setStatusMessage(
          extractApiErrorMessage(response.error, "Form execution failed or already submitted.")
        );
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to run form automation.");
    }
  };

  const handleInspectApplication = async (applicationId: string) => {
    const found = applications.find((item) => item.id === applicationId) ?? null;
    setSelectedApplication(found);
    const response = await getApplicationLogsApiV1ApplicationsApplicationIdLogsGet({
      path: { application_id: applicationId },
    });
    if (response.data) setSelectedLogs(response.data);
  };

  const handleSaveNotes = async (
    applicationId: string,
    notes: string,
    followUpAt: string | null
  ) => {
    const response = await updateApplicationApiV1ApplicationsApplicationIdPatch({
      path: { application_id: applicationId },
      body: { notes, follow_up_at: followUpAt },
    });
    if (response.data) {
      const updated = response.data;
      setSelectedApplication(updated);
      setApplications((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item))
      );
      setStatusMessage("Saved notes and follow-up reminder.");
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Application Pipeline"
        description="Autonomous discovery, matching, drafting, and safety-gated execution."
        actions={
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={runningPipeline}
              onClick={() => void handleRunFullPipeline()}
              className="rounded-lg bg-white px-3.5 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-zinc-200 disabled:opacity-50"
            >
              {runningPipeline ? "Running Pipeline..." : "Run Full Pipeline"}
            </button>
            <button
              type="button"
              onClick={() => void handleRunMatching()}
              className="rounded-lg border border-zinc-800 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
            >
              Match Discovered
            </button>
            <button
              type="button"
              onClick={() => void handleAutoApply()}
              className="rounded-lg border border-emerald-800/80 bg-emerald-950/70 px-3.5 py-2 text-xs font-medium text-emerald-300 hover:bg-emerald-900/60"
            >
              Run Auto-Apply
            </button>
          </div>
        }
      />

      <StatusBanner message={statusMessage} />

      {captchaNotice && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-700/70 bg-amber-950/50 px-4 py-3 text-sm text-amber-100">
          <div className="space-y-0.5">
            <div className="font-medium">Form paused for manual CAPTCHA verification</div>
            <p className="text-xs text-amber-200/80">
              JobPilot will never solve, bypass, or submit over a CAPTCHA. Verify in the live browser
              console to resume on the same page; unverified sessions expire without submitting.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <Link
              href={`/captcha/${captchaNotice.sessionId}`}
              className="rounded-lg bg-amber-400 px-3 py-1.5 text-xs font-semibold text-zinc-950 transition hover:bg-amber-300"
            >
              Open CAPTCHA console →
            </Link>
            <button
              type="button"
              onClick={() => setCaptchaNotice(null)}
              aria-label="Dismiss CAPTCHA notice"
              className="rounded border border-amber-800/70 px-2 py-1 text-xs text-amber-200 hover:bg-amber-900/50"
            >
              Dismiss
            </button>
          </div>
        </div>
      )}

      {summary && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-7">
          {(
            [
              { label: "Total Jobs", value: summary.total_jobs, tone: "text-white", status: "all" },
              {
                label: "Review Queue",
                value: summary.review_queue_count,
                tone: "text-sky-400",
                status: "matched",
              },
              {
                label: "Needs Input",
                value: summary.needs_input_count,
                tone: "text-amber-400",
                status: "needs_input",
              },
              {
                label: "Needs Verification",
                value: summary.needs_verification_count,
                tone: "text-orange-400",
                status: "needs_verification",
              },
              {
                label: "Submitted",
                value: summary.submitted_count,
                tone: "text-emerald-400",
                status: "submitted",
              },
              {
                label: "Failed",
                value: summary.failed_count,
                tone: "text-rose-400",
                status: "failed",
              },
              {
                label: "Follow-ups Due",
                value: summary.follow_ups_due_count,
                tone: "text-violet-400",
                status: null,
              },
            ] as ReadonlyArray<{
              label: string;
              value: number;
              tone: string;
              status: PipelineStatus | "all" | null;
            }>
          ).map((metricCard) => {
            const isActive =
              metricCard.status !== null &&
              metricCard.status !== "all" &&
              statusFilter === metricCard.status;
            return (
              <button
                key={metricCard.label}
                type="button"
                disabled={metricCard.status === null}
                onClick={() => {
                  if (metricCard.status === null) return;
                  if (metricCard.status === "all") {
                    setStatusFilter("all");
                    return;
                  }
                  const nextStatus = metricCard.status;
                  setStatusFilter((prev) => (prev === nextStatus ? "all" : nextStatus));
                }}
                className={`rounded-xl border px-4 py-3.5 text-left transition ${
                  isActive
                    ? "border-sky-500 bg-sky-950/30"
                    : "border-zinc-800/80 bg-[#111114] hover:border-zinc-700"
                } disabled:cursor-default disabled:hover:border-zinc-800/80`}
              >
                <div className="text-[11px] font-medium text-zinc-400">{metricCard.label}</div>
                <div className={`mt-1 text-2xl font-semibold tabular-nums ${metricCard.tone}`}>
                  {metricCard.value}
                </div>
              </button>
            );
          })}
        </div>
      )}

      <div className="space-y-3 rounded-xl border border-zinc-800/80 bg-[#111114] px-4 py-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <input
              type="search"
              value={searchQuery}
              onChange={(event) => setSearchQuery(event.target.value)}
              placeholder="Search role, company, location..."
              className="w-60 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white placeholder-zinc-500 focus:border-sky-500 focus:outline-none"
            />
            <select
              aria-label="Filter status"
              value={statusFilter}
              onChange={(event) => setStatusFilter(event.target.value as PipelineStatus | "all")}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Statuses</option>
              <option value="discovered">Discovered</option>
              <option value="matched">Matched (Review Queue)</option>
              <option value="drafted">Drafted</option>
              <option value="needs_input">Needs Input</option>
              <option value="needs_verification">Needs Verification</option>
              <option value="queued">Queued</option>
              <option value="submitted">Submitted</option>
              <option value="failed">Failed</option>
            </select>
            <select
              aria-label="Filter role domain"
              value={roleDomainFilter}
              onChange={(event) => {
                setRoleDomainFilter(event.target.value as RoleDomain | "all");
                setRoleCategoryFilter("all");
              }}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Domains (Tech &amp; Non-Tech)</option>
              <option value="tech">Tech Roles</option>
              <option value="non_tech">Non-Tech Roles</option>
              <option value="other">Other</option>
            </select>
            <select
              aria-label="Filter role category"
              value={roleCategoryFilter}
              onChange={(event) => setRoleCategoryFilter(event.target.value as RoleCategory | "all")}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Role Categories</option>
              {(roleDomainFilter === "all" || roleDomainFilter === "tech") && (
                <optgroup label="Tech Classifications">
                  {TECH_CATEGORY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </optgroup>
              )}
              {(roleDomainFilter === "all" || roleDomainFilter === "non_tech") && (
                <optgroup label="Non-Tech Classifications">
                  {NON_TECH_CATEGORY_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </optgroup>
              )}
            </select>
            <select
              aria-label="Filter work mode"
              value={remoteTypeFilter}
              onChange={(event) => setRemoteTypeFilter(event.target.value as RemoteType | "all")}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Work Modes</option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">Onsite</option>
              <option value="unknown">Unspecified</option>
            </select>
            <select
              aria-label="Filter apply method"
              value={applyMethodFilter}
              onChange={(event) => setApplyMethodFilter(event.target.value as ApplyMethod | "all")}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Apply Methods</option>
              <option value="auto_email">Direct Email</option>
              <option value="career_form">Career Form</option>
              <option value="google_form">Google Form</option>
              <option value="manual">Manual</option>
            </select>
            <select
              aria-label="Filter source"
              value={sourceFilter}
              onChange={(event) => setSourceFilter(event.target.value as JobSourceType | "all")}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Sources</option>
              <option value="infopark">Infopark</option>
              <option value="technopark">Technopark</option>
              <option value="cyberpark">Cyberpark</option>
              <option value="portal">Other Portals</option>
              <option value="remotive">Remotive</option>
              <option value="remoteok">RemoteOK</option>
              <option value="jobicy">Jobicy</option>
              <option value="arbeitnow">Arbeitnow</option>
              <option value="himalayas">Himalayas</option>
              <option value="hn_hiring">HN Hiring</option>
              <option value="working_nomads">Working Nomads</option>
              <option value="freelancer">Freelancer</option>
              <option value="greenhouse">Greenhouse</option>
              <option value="lever">Lever</option>
              <option value="ashby">Ashby</option>
              <option value="adzuna">Adzuna</option>
              <option value="imap">Email Alerts</option>
              <option value="paste">Pasted</option>
            </select>
            <select
              aria-label="Filter match score"
              value={minScoreFilter}
              onChange={(event) =>
                setMinScoreFilter(event.target.value as "all" | "0.7" | "0.4" | "0.2")
              }
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="all">All Scores</option>
              <option value="0.7">70%+ Strong Match</option>
              <option value="0.4">40%+ Good Match</option>
              <option value="0.2">20%+ Relevant</option>
            </select>
            <select
              aria-label="Sort applications"
              value={sortBy}
              onChange={(event) => setSortBy(event.target.value as ApplicationSortBy)}
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 focus:border-sky-500 focus:outline-none"
            >
              <option value="score_desc">Sort: Highest Match</option>
              <option value="score_asc">Sort: Lowest Match</option>
              <option value="updated_desc">Sort: Recently Updated</option>
            </select>
            <label className="flex items-center gap-1.5 text-xs text-zinc-300">
              <input
                type="checkbox"
                checked={passedOnly}
                onChange={(event) => setPassedOnly(event.target.checked)}
              />
              Passed Filters
            </label>
            <button
              type="button"
              onClick={handleResetFilters}
              className="rounded-lg border border-zinc-800 px-2.5 py-1.5 text-xs text-zinc-400 hover:text-white"
            >
              Reset
            </button>
          </div>

          <div className="flex items-center gap-2">
            {isRefreshing && !loading && (
              <span className="text-[11px] text-sky-400">Updating...</span>
            )}
            <div className="inline-flex rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setViewMode("board")}
                className={`rounded-md px-3 py-1 font-medium transition ${
                  viewMode === "board" ? "bg-zinc-800 text-white" : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                Board
              </button>
              <button
                type="button"
                onClick={() => setViewMode("table")}
                className={`rounded-md px-3 py-1 font-medium transition ${
                  viewMode === "table" ? "bg-zinc-800 text-white" : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                Table
              </button>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-zinc-800/70 pt-2.5 text-[11px] text-zinc-400">
          <span className="font-medium text-zinc-300">
            Showing {filteredApplications.length} results:
          </span>
          <button
            type="button"
            onClick={() =>
              setStatusFilter((prev) => (prev === "drafted" ? "all" : "drafted"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              statusFilter === "drafted"
                ? "border-indigo-500 bg-indigo-950/60 text-indigo-200"
                : "border-indigo-900/70 bg-indigo-950/40 text-indigo-300 hover:bg-indigo-900/50"
            }`}
          >
            Drafted
          </button>
          <button
            type="button"
            onClick={() =>
              setStatusFilter((prev) => (prev === "needs_input" ? "all" : "needs_input"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              statusFilter === "needs_input"
                ? "border-amber-500 bg-amber-950/60 text-amber-200"
                : "border-amber-900/70 bg-amber-950/40 text-amber-300 hover:bg-amber-900/50"
            }`}
          >
            Needs Input
          </button>
          <button
            type="button"
            onClick={() =>
              setStatusFilter((prev) => (prev === "submitted" ? "all" : "submitted"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              statusFilter === "submitted"
                ? "border-emerald-500 bg-emerald-900/60 text-emerald-100"
                : "border-emerald-900/70 bg-emerald-950/40 text-emerald-300 hover:bg-emerald-900/50"
            }`}
          >
            Submitted
          </button>
          <button
            type="button"
            onClick={() => {
              setRoleDomainFilter("tech");
              setRoleCategoryFilter("all");
            }}
            className="rounded-full border border-sky-800/70 bg-sky-950/40 px-2.5 py-0.5 text-sky-300 hover:bg-sky-900/50"
          >
            Tech: {classificationCounts.tech}
          </button>
          <button
            type="button"
            onClick={() => {
              setRoleDomainFilter("non_tech");
              setRoleCategoryFilter("all");
            }}
            className="rounded-full border border-amber-800/70 bg-amber-950/40 px-2.5 py-0.5 text-amber-300 hover:bg-amber-900/50"
          >
            Non-Tech: {classificationCounts.nonTech}
          </button>
          <button
            type="button"
            onClick={() =>
              setRemoteTypeFilter((prev) => (prev === "remote" ? "all" : "remote"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              remoteTypeFilter === "remote"
                ? "border-sky-500 bg-sky-950/60 text-sky-200"
                : "border-zinc-800 bg-zinc-950 hover:border-zinc-600 hover:text-zinc-200"
            }`}
          >
            Remote: {classificationCounts.remote}
          </button>
          <button
            type="button"
            onClick={() =>
              setRemoteTypeFilter((prev) => (prev === "hybrid" ? "all" : "hybrid"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              remoteTypeFilter === "hybrid"
                ? "border-sky-500 bg-sky-950/60 text-sky-200"
                : "border-zinc-800 bg-zinc-950 hover:border-zinc-600 hover:text-zinc-200"
            }`}
          >
            Hybrid: {classificationCounts.hybrid}
          </button>
          <button
            type="button"
            onClick={() =>
              setRemoteTypeFilter((prev) => (prev === "onsite" ? "all" : "onsite"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              remoteTypeFilter === "onsite"
                ? "border-sky-500 bg-sky-950/60 text-sky-200"
                : "border-zinc-800 bg-zinc-950 hover:border-zinc-600 hover:text-zinc-200"
            }`}
          >
            Onsite: {classificationCounts.onsite}
          </button>
          <button
            type="button"
            onClick={() =>
              setMinScoreFilter((prev) => (prev === "0.7" ? "all" : "0.7"))
            }
            className={`rounded-full border px-2.5 py-0.5 transition ${
              minScoreFilter === "0.7"
                ? "border-emerald-500 bg-emerald-900/60 text-emerald-100"
                : "border-emerald-900/70 bg-emerald-950/40 text-emerald-300 hover:bg-emerald-900/50"
            }`}
          >
            70%+ Match: {classificationCounts.strongMatch}
          </button>
        </div>
      </div>

      {viewMode === "board" && !loading ? (
        <ApplicationBoard
          applications={filteredApplications}
          onInspect={handleInspectApplication}
          onLoadMore={() => void handleLoadMore()}
        />
      ) : (
        <ApplicationTable
          applications={filteredApplications}
          loading={loading}
          onDraftEmail={handleDraftEmail}
          onSendEmail={handleSendEmail}
          onRunForm={handleRunForm}
          onMarkSubmitted={handleMarkSubmitted}
          onViewLogs={handleInspectApplication}
          onLoadMore={() => void handleLoadMore()}
        />
      )}

      {hasMore && (
        <div className="flex justify-center pt-2">
          <button
            type="button"
            disabled={loadingMore}
            onClick={() => void handleLoadMore()}
            className="rounded-lg border border-zinc-800 bg-zinc-900 px-4 py-2 text-xs text-zinc-300 hover:bg-zinc-800 disabled:opacity-50"
          >
            {loadingMore ? "Loading..." : `Load More (${applications.length} loaded)`}
          </button>
        </div>
      )}

      {selectedApplication && (
        <ApplicationDrawer
          key={selectedApplication.id}
          application={selectedApplication}
          logs={selectedLogs}
          templates={templates}
          onDraftEmail={handleDraftEmail}
          onSaveNotes={handleSaveNotes}
          onRunForm={handleRunForm}
          onResolveSubmitAttempt={handleResolveSubmitAttempt}
          onClose={() => setSelectedApplication(null)}
        />
      )}
    </div>
  );
}
