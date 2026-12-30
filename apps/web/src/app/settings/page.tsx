"use client";

import { type FormEvent, useCallback, useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { PageHeader } from "@/components/PageHeader";
import { StatusBanner } from "@/components/StatusBanner";
import {
  type GoogleOAuthStatusResponse,
  type RoleCategory,
  type RoleDomain,
  type UserRole,
  type UserSettingsRead,
  authorizeGoogleOauthApiV1AuthGoogleAuthorizeGet,
  disconnectGoogleOauthApiV1AuthGoogleDelete,
  getGoogleOauthStatusApiV1AuthGoogleStatusGet,
  listUsersAdminApiV1AuthUsersGet,
  updateUserRoleAdminApiV1AuthUsersUserIdRolePatch,
  zUserSettingsUpdate,
} from "@/lib/api";
import { USER_ROLE } from "@/lib/constants";
import { validateWithZod } from "@/lib/validation";

const DOMAIN_OPTIONS: ReadonlyArray<{ value: RoleDomain; label: string }> = [
  { value: "tech", label: "Tech Roles" },
  { value: "non_tech", label: "Non-Tech Roles" },
  { value: "other", label: "Other" },
];

const TECH_CATEGORY_OPTIONS: ReadonlyArray<{ value: RoleCategory; label: string }> = [
  { value: "backend", label: "Backend" },
  { value: "full_stack", label: "Full Stack" },
  { value: "frontend", label: "Frontend" },
  { value: "mobile", label: "Mobile" },
  { value: "devops_cloud", label: "DevOps / Cloud" },
  { value: "qa_testing", label: "QA / Testing" },
  { value: "data_ai_ml", label: "Data / AI / ML" },
  { value: "security", label: "Security" },
  { value: "architecture_lead", label: "Architect / Lead" },
  { value: "design_ux", label: "UI / UX Design" },
  { value: "product_management", label: "Product Management" },
  { value: "it_support", label: "IT Support" },
];

const NON_TECH_CATEGORY_OPTIONS: ReadonlyArray<{ value: RoleCategory; label: string }> = [
  { value: "sales_bd", label: "Sales / BD" },
  { value: "marketing", label: "Marketing" },
  { value: "operations", label: "Operations" },
  { value: "finance_accounting", label: "Finance & Accounting" },
  { value: "hr_recruiting", label: "HR & Recruiting" },
  { value: "customer_support", label: "Customer Support" },
  { value: "legal_compliance", label: "Legal & Compliance" },
  { value: "content_writing", label: "Content & Writing" },
  { value: "healthcare_research", label: "Healthcare & Research" },
  { value: "education_training", label: "Education & Training" },
];

export default function SettingsPage() {
  const { user, isAdmin, updateSettings, logout, logoutAll } = useAuth();
  const [autoApplyEnabled, setAutoApplyEnabled] = useState<boolean>(
    user?.auto_apply_enabled ?? false
  );
  const [dailyApplyLimit, setDailyApplyLimit] = useState<number>(
    user?.daily_apply_limit ?? 10
  );
  const [allowedDomains, setAllowedDomains] = useState<RoleDomain[]>(
    user?.auto_apply_role_domains ?? ["tech"]
  );
  const [allowedCategories, setAllowedCategories] = useState<RoleCategory[]>(
    user?.auto_apply_role_categories ?? []
  );
  const [managedUsers, setManagedUsers] = useState<UserSettingsRead[]>([]);
  const [gmailStatus, setGmailStatus] = useState<GoogleOAuthStatusResponse | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  useEffect(() => {
    if (user) {
      setAutoApplyEnabled(user.auto_apply_enabled);
      setDailyApplyLimit(user.daily_apply_limit);
      setAllowedDomains(user.auto_apply_role_domains ?? ["tech"]);
      setAllowedCategories(user.auto_apply_role_categories ?? []);
    }
  }, [user]);

  const loadAdminUsers = useCallback(async () => {
    if (!isAdmin) return;
    const response = await listUsersAdminApiV1AuthUsersGet();
    if (response.data) setManagedUsers(response.data);
  }, [isAdmin]);

  const loadGmailStatus = useCallback(async () => {
    const response = await getGoogleOauthStatusApiV1AuthGoogleStatusGet();
    if (response.data) {
      setGmailStatus(response.data);
    }
  }, []);

  useEffect(() => {
    void loadAdminUsers();
    void loadGmailStatus();
    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const gmailParam = params.get("gmail");
      if (gmailParam === "connected") {
        setStatusMessage("Connected Gmail OAuth 2.0 successfully.");
      } else if (gmailParam === "error") {
        const reason = params.get("reason") ?? "unknown error";
        setStatusMessage(`Gmail OAuth connection failed: ${reason}`);
      }
    }
  }, [loadAdminUsers, loadGmailStatus]);

  const toggleDomain = (domain: RoleDomain) => {
    setAllowedDomains((previous) =>
      previous.includes(domain)
        ? previous.filter((item) => item !== domain)
        : [...previous, domain]
    );
  };

  const toggleCategory = (category: RoleCategory) => {
    setAllowedCategories((previous) =>
      previous.includes(category)
        ? previous.filter((item) => item !== category)
        : [...previous, category]
    );
  };

  const handleSaveSettings = async (event: FormEvent) => {
    event.preventDefault();
    setStatusMessage(null);
    const validation = validateWithZod(zUserSettingsUpdate, {
      auto_apply_enabled: autoApplyEnabled,
      daily_apply_limit: dailyApplyLimit,
      auto_apply_role_domains: allowedDomains,
      auto_apply_role_categories: allowedCategories,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const updated = await updateSettings(validation.data);
    if (updated) {
      setStatusMessage("Updated auto-apply safety settings.");
    } else {
      setStatusMessage("Failed to update settings.");
    }
  };

  const handleConnectGmail = async () => {
    setStatusMessage(null);
    const response = await authorizeGoogleOauthApiV1AuthGoogleAuthorizeGet();
    if (response.data?.authorize_url) {
      window.location.href = response.data.authorize_url;
      return;
    }
    setStatusMessage("Google OAuth is not configured on the backend (.env).");
  };

  const handleDisconnectGmail = async () => {
    setStatusMessage(null);
    const response = await disconnectGoogleOauthApiV1AuthGoogleDelete();
    if (response.data) {
      setStatusMessage(response.data.message);
      await loadGmailStatus();
    }
  };

  const handleRoleChange = async (userId: string, role: UserRole) => {
    const response = await updateUserRoleAdminApiV1AuthUsersUserIdRolePatch({
      path: { user_id: userId },
      body: { role },
    });
    if (response.data) {
      const updated = response.data;
      setManagedUsers((previous) =>
        previous.map((item) => (item.id === updated.id ? updated : item))
      );
      setStatusMessage(`Updated role for ${updated.email} to ${updated.role}.`);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Account & Safety Settings"
        description="Manage your account session, auto-apply permissions, and daily submission limits."
      />

      <StatusBanner message={statusMessage} />

      {user && (
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-800/80 bg-[#111114] p-5 text-sm">
          <div>
            <div className="font-medium text-white">{user.email}</div>
            <div className="mt-0.5 text-xs capitalize text-zinc-400">
              Account Role: {user.role}
            </div>
          </div>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => void logout()}
              className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800"
            >
              Sign Out
            </button>
            <button
              type="button"
              onClick={() => void logoutAll()}
              className="rounded-lg border border-rose-800/80 bg-rose-950/40 px-3 py-1.5 text-xs text-rose-300 hover:bg-rose-900/40"
            >
              Revoke All Sessions
            </button>
          </div>
        </div>
      )}

      {user && (
        <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-800/80 bg-[#111114] p-5 text-sm">
          <div>
            <div className="font-medium text-white">Gmail OAuth 2.0 (Send Applications)</div>
            <div className="mt-0.5 text-xs text-zinc-400">
              {gmailStatus === null
                ? "Checking Gmail connection..."
                : !gmailStatus.configured
                  ? "Google OAuth client ID/secret not configured in backend .env"
                  : gmailStatus.connected
                    ? `Connected as ${gmailStatus.gmail_email}`
                    : "Not connected — connect your Gmail so applications send from your own account."}
            </div>
          </div>
          <div className="flex gap-2">
            {gmailStatus?.configured && (
              <button
                type="button"
                onClick={() => void handleConnectGmail()}
                className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500"
              >
                {gmailStatus.connected ? "Reconnect Gmail" : "Connect Gmail (OAuth 2.0)"}
              </button>
            )}
            {gmailStatus?.connected && (
              <button
                type="button"
                onClick={() => void handleDisconnectGmail()}
                className="rounded-lg border border-zinc-700 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800"
              >
                Disconnect
              </button>
            )}
          </div>
        </section>
      )}

      <form
        onSubmit={(event) => void handleSaveSettings(event)}
        className="max-w-lg space-y-4 rounded-xl border border-zinc-800/80 bg-[#111114] p-6"
      >
        <h2 className="text-sm font-semibold text-white">Auto-Apply Safety Controls</h2>
        <label className="flex items-center gap-2 text-xs text-zinc-300">
          <input
            type="checkbox"
            checked={autoApplyEnabled}
            onChange={(event) => setAutoApplyEnabled(event.target.checked)}
          />
          Enable Auto-Apply (off by default)
        </label>
        <label className="block text-xs font-medium text-zinc-300">
          Daily Apply Limit (default 10)
          <input
            type="number"
            min={1}
            max={100}
            value={dailyApplyLimit}
            onChange={(event) => setDailyApplyLimit(Number(event.target.value) || 10)}
            className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white"
          />
        </label>
        <div className="space-y-2">
          <div className="text-xs font-medium text-zinc-300">
            Auto-Apply Allowed Role Domains (defaults to Tech only)
          </div>
          <div className="flex flex-wrap gap-3">
            {DOMAIN_OPTIONS.map((opt) => (
              <label key={opt.value} className="flex items-center gap-1.5 text-xs text-zinc-300">
                <input
                  type="checkbox"
                  checked={allowedDomains.includes(opt.value)}
                  onChange={() => toggleDomain(opt.value)}
                />
                {opt.label}
              </label>
            ))}
          </div>
        </div>
        <div className="space-y-3">
          <div className="text-xs font-medium text-zinc-300">
            Optional: Restrict Auto-Apply to Specific Categories (leave empty for all)
          </div>
          <div className="space-y-2">
            <div className="text-[11px] font-medium text-sky-400">Tech Categories</div>
            <div className="flex flex-wrap gap-2.5">
              {TECH_CATEGORY_OPTIONS.map((opt) => (
                <label key={opt.value} className="flex items-center gap-1.5 text-xs text-zinc-300">
                  <input
                    type="checkbox"
                    checked={allowedCategories.includes(opt.value)}
                    onChange={() => toggleCategory(opt.value)}
                  />
                  {opt.label}
                </label>
              ))}
            </div>
          </div>
          <div className="space-y-2">
            <div className="text-[11px] font-medium text-amber-400">Non-Tech Categories</div>
            <div className="flex flex-wrap gap-2.5">
              {NON_TECH_CATEGORY_OPTIONS.map((opt) => (
                <label key={opt.value} className="flex items-center gap-1.5 text-xs text-zinc-300">
                  <input
                    type="checkbox"
                    checked={allowedCategories.includes(opt.value)}
                    onChange={() => toggleCategory(opt.value)}
                  />
                  {opt.label}
                </label>
              ))}
            </div>
          </div>
        </div>
        <button
          type="submit"
          className="rounded-lg bg-white px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-zinc-200"
        >
          Save Safety Settings
        </button>
      </form>

      {isAdmin && (
        <section className="space-y-3 rounded-xl border border-zinc-800/80 bg-[#111114] p-6">
          <h2 className="text-sm font-semibold text-white">Admin: User &amp; Role Management</h2>
          <div className="divide-y divide-zinc-800 rounded-lg border border-zinc-800 bg-zinc-950">
            {managedUsers.map((managed) => (
              <div
                key={managed.id}
                className="flex items-center justify-between px-4 py-3 text-xs"
              >
                <div>
                  <span className="font-medium text-white">{managed.email}</span>
                  <span className="ml-2 font-mono text-zinc-500">
                    limit: {managed.daily_apply_limit}
                  </span>
                </div>
                <select
                  aria-label={`Role for ${managed.email}`}
                  value={managed.role}
                  onChange={(event) =>
                    void handleRoleChange(managed.id, event.target.value as UserRole)
                  }
                  className="rounded border border-zinc-800 bg-zinc-900 px-2 py-1 text-xs text-zinc-200"
                >
                  <option value={USER_ROLE.USER}>{USER_ROLE.USER}</option>
                  <option value={USER_ROLE.ADMIN}>{USER_ROLE.ADMIN}</option>
                </select>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
