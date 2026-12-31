"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";

import { useAuth } from "@/components/AuthContext";
import { StatusBanner } from "@/components/StatusBanner";
import { listAutomationSessions, zAuthLoginRequest, zAuthRegisterRequest } from "@/lib/api";
import { APP_ROUTES } from "@/lib/constants";
import { validateWithZod } from "@/lib/validation";

const NAV_ITEMS: { href: string; label: string }[] = [
  { href: APP_ROUTES.PIPELINE, label: "Pipeline" },
  { href: APP_ROUTES.JOBS, label: "Sources & Jobs" },
  { href: APP_ROUTES.CAPTCHA, label: "CAPTCHA" },
  { href: APP_ROUTES.TEMPLATES, label: "Templates" },
  { href: APP_ROUTES.PROFILE, label: "Candidate Profile" },
  { href: APP_ROUTES.SETTINGS, label: "Auth & Safety" },
];

export function AuthGate({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { user, checking, login, register, logout } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState<string>("");
  const [password, setPassword] = useState<string>("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [activeCaptchaCount, setActiveCaptchaCount] = useState<number>(0);

  useEffect(() => {
    if (!user) {
      setActiveCaptchaCount(0);
      return;
    }
    let cancelled = false;

    const refreshCount = async () => {
      try {
        const response = await listAutomationSessions({
          query: { active_only: true, limit: 100 },
        });
        if (!cancelled && response.data) {
          setActiveCaptchaCount(response.data.length);
        }
      } catch {
        // Badge count is best-effort; the CAPTCHA page surfaces explicit errors.
      }
    };

    void refreshCount();
    const timer = setInterval(() => void refreshCount(), 10_000);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [user]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setErrorMessage(null);
    const schema = mode === "login" ? zAuthLoginRequest : zAuthRegisterRequest;
    const validation = validateWithZod(schema, { email, password });
    if (!validation.success) {
      setErrorMessage(validation.error);
      return;
    }

    const ok =
      mode === "login"
        ? await login(validation.data.email, validation.data.password)
        : await register(validation.data.email, validation.data.password);

    if (ok) {
      setPassword("");
    } else {
      setErrorMessage(
        mode === "login" ? "Invalid email or password." : "Could not register account."
      );
    }
  };

  if (checking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#09090b] text-xs tracking-wide text-zinc-400">
        VERIFYING SESSION...
      </div>
    );
  }

  if (!user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#09090b] px-4">
        <div className="w-full max-w-md space-y-6 rounded-2xl border border-zinc-800 bg-[#111114] p-8 shadow-2xl">
          <div className="space-y-1">
            <div className="inline-flex items-center gap-2 text-xs font-semibold uppercase tracking-widest text-sky-400">
              <span className="h-2 w-2 rounded-full bg-sky-400" />
              JobPilot Engine
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-white">
              {mode === "login" ? "Sign in to workspace" : "Create your account"}
            </h1>
            <p className="text-sm text-zinc-400">
              Short-lived access tokens with automatic rotating refresh tokens.
            </p>
          </div>

          <StatusBanner message={errorMessage} />

          <form
            key={mode}
            onSubmit={(event) => void handleSubmit(event)}
            className="space-y-4"
          >
            <label className="block text-xs font-medium text-zinc-300">
              Email Address
              <input
                type="email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                required
                autoComplete="email"
                placeholder="you@domain.com"
                className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3.5 py-2.5 text-sm text-white placeholder-zinc-600 focus:border-sky-500 focus:outline-none"
              />
            </label>
            <label className="block text-xs font-medium text-zinc-300">
              Password
              <input
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                required
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                placeholder="Minimum 8 characters"
                className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3.5 py-2.5 text-sm text-white placeholder-zinc-600 focus:border-sky-500 focus:outline-none"
              />
            </label>
            <button
              type="submit"
              className="w-full rounded-lg bg-white px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-zinc-200"
            >
              {mode === "login" ? "Continue" : "Create Workspace"}
            </button>
          </form>

          <button
            type="button"
            onClick={() => {
              setErrorMessage(null);
              setEmail("");
              setPassword("");
              setMode(mode === "login" ? "register" : "login");
            }}
            className="w-full text-center text-xs text-zinc-400 hover:text-zinc-200"
          >
            {mode === "login" ? "New to JobPilot? Create an account" : "Have an account? Sign in"}
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="flex w-full flex-col justify-between border-b border-zinc-800/80 bg-[#0d0d10] px-4 py-5 md:w-64 md:shrink-0 md:border-b-0 md:border-r">
        <div className="space-y-6">
          <div className="flex items-center justify-between px-2">
            <Link href="/" className="flex items-center gap-2.5 text-base font-semibold text-white">
              <span className="flex h-7 w-7 items-center justify-center rounded-md bg-white text-xs font-bold text-zinc-950">
                JP
              </span>
              <span>JobPilot</span>
            </Link>
            <span className="rounded border border-zinc-800 bg-zinc-900 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">
              v1.0
            </span>
          </div>

          <nav className="flex flex-row gap-1 overflow-x-auto md:flex-col">
            {NAV_ITEMS.map((item) => {
              const active =
                pathname === item.href ||
                (item.href !== APP_ROUTES.PIPELINE && pathname.startsWith(`${item.href}/`));
              const isCaptchaNav = item.href === APP_ROUTES.CAPTCHA;
              const showBadge = isCaptchaNav && activeCaptchaCount > 0;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-label={
                    showBadge ? `${item.label} (${activeCaptchaCount} active)` : item.label
                  }
                  className={`flex items-center justify-between gap-2 whitespace-nowrap rounded-lg px-3 py-2 text-sm font-medium transition ${
                    active
                      ? "bg-zinc-800/90 text-white"
                      : "text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
                  }`}
                >
                  <span>{item.label}</span>
                  <span className="flex items-center gap-1.5">
                    {showBadge && (
                      <span
                        title={`${activeCaptchaCount} CAPTCHA session(s) need attention`}
                        className="rounded-full border border-amber-700/70 bg-amber-950/80 px-1.5 py-0.5 font-mono text-[10px] font-semibold leading-none text-amber-300"
                      >
                        {activeCaptchaCount}
                      </span>
                    )}
                    {active && <span className="h-1.5 w-1.5 rounded-full bg-sky-400" />}
                  </span>
                </Link>
              );
            })}
          </nav>
        </div>

        <div className="mt-6 hidden space-y-3 border-t border-zinc-800/80 pt-4 md:block">
          <div className="rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-3 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-zinc-400">Auto-Apply</span>
              <span
                className={`font-mono text-[11px] font-semibold ${
                  user.auto_apply_enabled ? "text-emerald-400" : "text-zinc-500"
                }`}
              >
                {user.auto_apply_enabled ? "ACTIVE" : "OFF"}
              </span>
            </div>
            <div className="mt-1 text-[11px] text-zinc-500">
              Daily cap: {user.daily_apply_limit} / day
            </div>
          </div>

          <div className="flex items-center justify-between px-1">
            <div className="min-w-0">
              <div className="truncate text-xs font-medium text-zinc-200">{user.email}</div>
              <div className="font-mono text-[10px] uppercase text-zinc-500">{user.role}</div>
            </div>
            <button
              type="button"
              onClick={() => void logout()}
              className="rounded border border-zinc-800 px-2 py-1 text-[11px] text-zinc-400 hover:bg-zinc-900 hover:text-white"
            >
              Exit
            </button>
          </div>
        </div>
      </aside>

      <main className="min-w-0 flex-1 bg-[#09090b] px-6 py-8 lg:px-10">{children}</main>
    </div>
  );
}
