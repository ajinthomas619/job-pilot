"use client";

import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";

import { PageHeader } from "@/components/PageHeader";
import { StatusBanner } from "@/components/StatusBanner";
import {
  type EmailTemplateRead,
  type PresetEmailTemplateRead,
  type ProfileRead,
  createTemplateApiV1TemplatesPost,
  deleteTemplateApiV1TemplatesTemplateIdDelete,
  getProfileApiV1ProfileGet,
  getTemplatePresetsApiV1TemplatesPresetsGet,
  listTemplatesApiV1TemplatesGet,
  updateTemplateApiV1TemplatesTemplateIdPatch,
  zEmailTemplateCreate,
} from "@/lib/api";
import { validateWithZod } from "@/lib/validation";

const TEMPLATE_SLOTS = [
  "full_name",
  "headline",
  "years_of_experience",
  "recent_companies",
  "experience_prose",
  "natural_skills_prose",
  "education_summary",
  "top_skills",
  "email",
  "phone",
  "location",
  "summary",
  "notice_period_days",
  "current_salary",
  "expected_salary",
  "github_url",
  "linkedin_url",
  "portfolio_url",
  "job_title",
  "company",
  "why_fit_snippet",
];

const FALLBACK_CONTEXT: Record<string, string> = {
  full_name: "Your Name",
  headline: "Product Engineer",
  years_of_experience: "2.5",
  recent_companies: "Carestack and Logezy Limited",
  experience_prose: "building event-driven microservices and migrating legacy systems to modern stacks",
  natural_skills_prose: "React, Vue, and database technologies including PostgreSQL and MongoDB",
  experience_summary: "Product Engineer at Carestack; Software Engineer at Logezy Limited",
  education_summary: "B.Tech in Computer Science",
  top_skills: "Node.js, NestJS, and TypeScript",
  email: "you@example.com",
  phone: "+1-555-0100",
  location: "Remote",
  summary: "Experienced engineer building scalable web and backend platforms.",
  notice_period_days: "30",
  current_salary: "",
  expected_salary: "",
  skills_summary: "Node.js (2.5y), NestJS (2.5y), TypeScript (2.5y), PostgreSQL (2.5y)",
  github_url: "https://github.com/username",
  linkedin_url: "https://linkedin.com/in/username",
  portfolio_url: "https://portfolio.dev",
  job_title: "Node.js Developer",
  company: "iNautical Software",
  why_fit_snippet:
    "I have developed a strong background in architecting scalable SaaS platforms using Node.js, NestJS, and TypeScript.",
};

function joinNatural(items: string[]): string {
  const cleaned = items.map((s) => s.trim()).filter(Boolean);
  if (cleaned.length === 0) return "";
  if (cleaned.length === 1) return cleaned[0] ?? "";
  if (cleaned.length === 2) return `${cleaned[0] ?? ""} and ${cleaned[1] ?? ""}`;
  return `${cleaned.slice(0, -1).join(", ")}, and ${cleaned[cleaned.length - 1] ?? ""}`;
}

function renderSamplePreview(templateText: string, context: Record<string, string>): string {
  let rendered = templateText.replace(
    /\{%\s*if\s+([a-zA-Z0-9_]+)(?:\s+and\s+([a-zA-Z0-9_]+))?\s*%\}([\s\S]*?)\{%\s*endif\s*%\}/g,
    (_, v1: string, v2: string | undefined, body: string) => {
      const has1 = Boolean(context[v1]);
      const has2 = v2 ? Boolean(context[v2]) : true;
      const elifParts = body.split(/\{%\s*elif\s+([a-zA-Z0-9_]+)\s*%\}/);
      if (has1 && has2) return elifParts[0] ?? "";
      if (elifParts.length >= 3) {
        const elifVar = elifParts[1] ?? "";
        const elifBody = elifParts[2] ?? "";
        if (context[elifVar]) return elifBody;
      }
      return "";
    }
  );
  rendered = rendered.replace(/\{%[\s\S]*?%\}/g, "");
  return rendered.replace(
    /\{\{\s*([a-zA-Z0-9_]+)(?:\s+or\s+([a-zA-Z0-9_]+))?\s*\}\}/g,
    (_, key: string, altKey: string | undefined) => {
      if (context[key]) return context[key];
      if (altKey && context[altKey]) return context[altKey];
      return FALLBACK_CONTEXT[key] || `[${key}]`;
    }
  );
}

export default function TemplatesPage() {
  const [templates, setTemplates] = useState<EmailTemplateRead[]>([]);
  const [presets, setPresets] = useState<PresetEmailTemplateRead[]>([]);
  const [profile, setProfile] = useState<ProfileRead | null>(null);
  const [selectedCategory, setSelectedCategory] = useState<string>("All");
  const [presetSearch, setPresetSearch] = useState<string>("");
  const [templateName, setTemplateName] = useState<string>("");
  const [subjectTemplate, setSubjectTemplate] = useState<string>(
    "Application for {{ job_title }} at {{ company }} - {{ full_name }}"
  );
  const [bodyTemplate, setBodyTemplate] = useState<string>(
    "I am writing to express my interest in the {{ job_title }} position at {{ company }}. " +
      "{% if headline and years_of_experience %}As a {{ headline }} with over {{ years_of_experience }} years of experience, " +
      "{% elif headline %}As a {{ headline }}, {% endif %}" +
      "{{ why_fit_snippet }} " +
      "{% if recent_companies %}In my recent roles at {{ recent_companies }}, I focused on {{ experience_prose }}. {% endif %}" +
      "{% if natural_skills_prose %}I am comfortable working across the full stack, with proficiency in {{ natural_skills_prose }}.{% endif %}\n\n" +
      "I have attached my resume, which provides further detail on my professional experience " +
      "and technical skills. I would welcome the opportunity to discuss how my background in " +
      "backend architecture and system design can contribute to your team.\n\n" +
      "Thank you for your time and consideration.\n\n" +
      "Sincerely,\n" +
      "{{ full_name }}"
  );
  const [isDefault, setIsDefault] = useState<boolean>(false);
  const [busy, setBusy] = useState<boolean>(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const loadTemplates = useCallback(async () => {
    try {
      const [templatesRes, presetsRes, profileRes] = await Promise.all([
        listTemplatesApiV1TemplatesGet(),
        getTemplatePresetsApiV1TemplatesPresetsGet(),
        getProfileApiV1ProfileGet(),
      ]);
      if (templatesRes.data) setTemplates(templatesRes.data);
      if (presetsRes.data) setPresets(presetsRes.data);
      if (profileRes.data) setProfile(profileRes.data);
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to load templates.");
    }
  }, []);

  useEffect(() => {
    void loadTemplates();
  }, [loadTemplates]);

  const previewContext = useMemo<Record<string, string>>(() => {
    if (!profile) return FALLBACK_CONTEXT;
    const skillsSummary = profile.skills
      .map((item) => `${item.name} (${item.years}y)`)
      .join(", ");
    const skillNames = profile.skills.map((item) => item.name.trim()).filter(Boolean);
    const topSkills = joinNatural(skillNames.slice(0, 5));
    const naturalSkillsProse = joinNatural(skillNames.slice(0, 6));
    const companyList = (profile.work_experiences ?? [])
      .slice(0, 2)
      .map((item) => item.company.trim())
      .filter(Boolean);
    const recentCompanies = joinNatural(companyList);
    const highlightsList = (profile.work_experiences ?? [])
      .slice(0, 2)
      .map((item) => (item.highlights ?? "").trim().replace(/\.$/, ""))
      .filter(Boolean);
    const experienceProse =
      highlightsList.length > 0
        ? highlightsList.join("; ")
        : (profile.summary.trim().split(".")[0] ?? "delivering scalable production systems");
    const experienceSummary = (profile.work_experiences ?? [])
      .slice(0, 3)
      .map((item) => `${item.role} at ${item.company}`)
      .join("; ");
    const educationSummary = (profile.educations ?? [])
      .slice(0, 2)
      .map((item) => `${item.degree} from ${item.institution}`)
      .join("; ");
    const expectedSalary =
      profile.expected_salary_min !== null &&
      profile.expected_salary_min !== undefined &&
      profile.expected_salary_max !== null &&
      profile.expected_salary_max !== undefined
        ? `${profile.salary_currency} ${profile.expected_salary_min}-${profile.expected_salary_max}`
        : "";
    const currentSalary =
      profile.current_salary !== null && profile.current_salary !== undefined
        ? `${profile.salary_currency} ${profile.current_salary}`
        : "";
    return {
      full_name: profile.full_name.trim(),
      headline: profile.headline.trim(),
      years_of_experience:
        profile.years_of_experience !== null &&
        profile.years_of_experience !== undefined &&
        profile.years_of_experience > 0
          ? String(profile.years_of_experience)
          : "",
      recent_companies: recentCompanies,
      experience_prose: experienceProse,
      natural_skills_prose: naturalSkillsProse,
      experience_summary: experienceSummary,
      education_summary: educationSummary,
      top_skills: topSkills,
      email: profile.email.trim(),
      phone: profile.phone.trim(),
      location: profile.location.trim(),
      summary: profile.summary.trim(),
      notice_period_days:
        profile.notice_period_days !== null && profile.notice_period_days !== undefined
          ? String(profile.notice_period_days)
          : "",
      current_salary: currentSalary,
      expected_salary: expectedSalary,
      skills_summary: skillsSummary,
      github_url: (profile.github_url ?? "").trim(),
      linkedin_url: (profile.linkedin_url ?? "").trim(),
      portfolio_url: (profile.portfolio_url ?? "").trim(),
      job_title: FALLBACK_CONTEXT.job_title ?? "Node.js Developer",
      company: FALLBACK_CONTEXT.company ?? "iNautical Software",
      why_fit_snippet: skillNames.length
        ? `I have developed a strong background in building scalable production systems using ${joinNatural(skillNames.slice(0, 4))}.`
        : profile.summary.trim() || (FALLBACK_CONTEXT.why_fit_snippet ?? ""),
    };
  }, [profile]);

  const previewSubject = useMemo(
    () => renderSamplePreview(subjectTemplate, previewContext),
    [subjectTemplate, previewContext]
  );
  const previewBody = useMemo(
    () => renderSamplePreview(bodyTemplate, previewContext),
    [bodyTemplate, previewContext]
  );

  const categories = useMemo(() => {
    const unique = Array.from(new Set(presets.map((preset) => preset.category)));
    return ["All", ...unique];
  }, [presets]);

  const filteredPresets = useMemo(() => {
    const query = presetSearch.trim().toLowerCase();
    return presets.filter((preset) => {
      if (selectedCategory !== "All" && preset.category !== selectedCategory) return false;
      if (!query) return true;
      return `${preset.name} ${preset.description} ${preset.category}`.toLowerCase().includes(query);
    });
  }, [presets, selectedCategory, presetSearch]);

  const handleInsertSlot = (slot: string) => {
    setBodyTemplate((previous) => `${previous} {{ ${slot} }}`);
  };

  const handleCreateTemplate = async (event: FormEvent) => {
    event.preventDefault();
    setStatusMessage(null);
    const validation = validateWithZod(zEmailTemplateCreate, {
      name: templateName,
      subject_template: subjectTemplate,
      body_template: bodyTemplate,
      is_default: isDefault,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    setBusy(true);
    try {
      const response = await createTemplateApiV1TemplatesPost({ body: validation.data });
      if (response.data) {
        const created = response.data;
        setTemplates((previous) => [
          created,
          ...previous.map((item) => (created.is_default ? { ...item, is_default: false } : item)),
        ]);
        setTemplateName("");
        setIsDefault(false);
        setStatusMessage("Template created.");
      } else if (response.error) {
        setStatusMessage("Failed to create template (check Jinja2 syntax or blank fields).");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to create template.");
    } finally {
      setBusy(false);
    }
  };

  const handleInstallPreset = async (preset: PresetEmailTemplateRead, makeDefault: boolean) => {
    setStatusMessage(null);
    setBusy(true);
    try {
      const response = await createTemplateApiV1TemplatesPost({
        body: {
          name: preset.name,
          subject_template: preset.subject_template,
          body_template: preset.body_template,
          is_default: makeDefault,
        },
      });
      if (response.data) {
        const created = response.data;
        setTemplates((previous) => [
          created,
          ...previous.map((item) => (created.is_default ? { ...item, is_default: false } : item)),
        ]);
        setStatusMessage(
          makeDefault
            ? `Added "${created.name}" and set it as your default email template.`
            : `Added "${created.name}" as an optional selectable template.`
        );
      } else {
        setStatusMessage("Failed to add predefined template.");
      }
    } catch (error) {
      setStatusMessage(
        error instanceof Error ? error.message : "Failed to add predefined template."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleLoadPresetIntoEditor = (preset: PresetEmailTemplateRead) => {
    setTemplateName(preset.name);
    setSubjectTemplate(preset.subject_template);
    setBodyTemplate(preset.body_template);
    setStatusMessage(`Loaded "${preset.name}" into editor. Customize and click Save Template.`);
  };

  const handleSetDefault = async (templateId: string) => {
    setStatusMessage(null);
    setBusy(true);
    try {
      const response = await updateTemplateApiV1TemplatesTemplateIdPatch({
        path: { template_id: templateId },
        body: { is_default: true },
      });
      if (response.data) {
        const updated = response.data;
        setTemplates((previous) =>
          previous.map((item) => ({
            ...item,
            is_default: item.id === updated.id,
          }))
        );
        setStatusMessage(`"${updated.name}" is now your default template.`);
      } else {
        setStatusMessage("Failed to update default template.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to update default.");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteTemplate = async (templateId: string) => {
    setBusy(true);
    try {
      const response = await deleteTemplateApiV1TemplatesTemplateIdDelete({
        path: { template_id: templateId },
      });
      if (response.data) {
        await loadTemplates();
        setStatusMessage("Template deleted.");
      } else {
        setStatusMessage("Failed to delete template.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to delete template.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-8">
      <PageHeader
        title="Email Template Studio"
        description="Sandboxed Jinja2 templates with 16 predefined presets, default selection, and fact-grounded slots."
      />

      <StatusBanner message={statusMessage} />

      <div className="grid gap-6 lg:grid-cols-2">
        <form
          onSubmit={(event) => void handleCreateTemplate(event)}
          className="space-y-4 rounded-xl border border-zinc-800/80 bg-[#111114] p-6"
        >
          <label className="block text-xs font-medium text-zinc-300">
            Template Name
            <input
              type="text"
              value={templateName}
              onChange={(event) => setTemplateName(event.target.value)}
              placeholder="Node.js / NestJS Product Engineer"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Subject Template
            <input
              type="text"
              value={subjectTemplate}
              onChange={(event) => setSubjectTemplate(event.target.value)}
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-xs text-white"
            />
          </label>

          <div className="space-y-1.5">
            <div className="text-[11px] font-medium text-zinc-400">Insert Verified Slot</div>
            <div className="flex flex-wrap gap-1.5">
              {TEMPLATE_SLOTS.map((slot) => (
                <button
                  key={slot}
                  type="button"
                  onClick={() => handleInsertSlot(slot)}
                  className="rounded border border-zinc-800 bg-zinc-950 px-2 py-1 font-mono text-[11px] text-sky-400 hover:border-sky-700"
                >
                  {`{{ ${slot} }}`}
                </button>
              ))}
            </div>
          </div>

          <label className="block text-xs font-medium text-zinc-300">
            Body Template
            <textarea
              rows={8}
              value={bodyTemplate}
              onChange={(event) => setBodyTemplate(event.target.value)}
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 font-mono text-xs text-white"
            />
          </label>

          <label className="flex items-center gap-2 text-xs text-zinc-300">
            <input
              type="checkbox"
              checked={isDefault}
              onChange={(event) => setIsDefault(event.target.checked)}
            />
            Set as default template
          </label>

          <button
            type="submit"
            disabled={busy}
            className="rounded-lg bg-white px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-zinc-200 disabled:opacity-50"
          >
            {busy ? "Saving..." : "Save Template"}
          </button>
        </form>

        <div className="space-y-3 rounded-xl border border-zinc-800/80 bg-[#111114] p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Live Candidate Profile Preview
            </div>
            {profile?.full_name && (
              <span className="rounded-full border border-emerald-800/80 bg-emerald-950/60 px-2.5 py-0.5 text-[10px] font-medium text-emerald-300">
                Using Profile: {profile.full_name}
              </span>
            )}
          </div>
          <div className="rounded-lg border border-zinc-800 bg-zinc-950 p-4">
            <div className="border-b border-zinc-800 pb-2 text-xs text-zinc-400">
              Subject: <span className="font-medium text-white">{previewSubject}</span>
            </div>
            <pre className="mt-3 whitespace-pre-wrap font-sans text-xs leading-relaxed text-zinc-300">
              {previewBody}
            </pre>
          </div>
        </div>
      </div>

      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white">
              My Saved Templates ({templates.length})
            </h2>
            <p className="text-xs text-zinc-400">
              Your default template is used automatically when drafting or auto-applying. You can
              also pick any optional template per application in the Dashboard drawer.
            </p>
          </div>
        </div>

        <div className="space-y-3">
          {templates.map((template) => (
            <div
              key={template.id}
              className="rounded-xl border border-zinc-800/80 bg-[#111114] p-5"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="font-semibold text-white">
                  {template.name}{" "}
                  {template.is_default ? (
                    <span className="ml-2 rounded-full border border-sky-800 bg-sky-950 px-2 py-0.5 font-mono text-[10px] text-sky-300">
                      DEFAULT
                    </span>
                  ) : (
                    <span className="ml-2 rounded-full border border-zinc-700 bg-zinc-900 px-2 py-0.5 font-mono text-[10px] text-zinc-400">
                      OPTIONAL
                    </span>
                  )}
                </div>
                <div className="flex items-center gap-3">
                  {!template.is_default && (
                    <button
                      type="button"
                      onClick={() => void handleSetDefault(template.id)}
                      className="rounded border border-sky-800/80 bg-sky-950/50 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-900/60"
                    >
                      Set as Default
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleDeleteTemplate(template.id)}
                    className="text-xs text-rose-400 hover:text-rose-300"
                  >
                    Delete
                  </button>
                </div>
              </div>
              <div className="mt-2 text-xs text-zinc-400">
                Subject: {template.subject_template}
              </div>
              <pre className="mt-2 whitespace-pre-wrap rounded-lg border border-zinc-800 bg-zinc-950 p-3 font-mono text-xs text-zinc-300">
                {template.body_template}
              </pre>
            </div>
          ))}
        </div>
      </section>

      <section className="space-y-4 border-t border-zinc-800/80 pt-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-white">
              Predefined Template Library ({presets.length} Presets)
            </h2>
            <p className="text-xs text-zinc-400">
              Add any preset as an optional template, set it as your default, or load it into the
              editor to customize.
            </p>
          </div>
          <input
            type="search"
            value={presetSearch}
            onChange={(event) => setPresetSearch(event.target.value)}
            placeholder="Search presets..."
            className="w-60 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white placeholder:text-zinc-500"
          />
        </div>

        <div className="flex flex-wrap gap-1.5">
          {categories.map((category) => (
            <button
              key={category}
              type="button"
              onClick={() => setSelectedCategory(category)}
              className={`rounded-full px-3 py-1 text-xs transition ${
                selectedCategory === category
                  ? "bg-white font-semibold text-zinc-950"
                  : "border border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-white"
              }`}
            >
              {category}
            </button>
          ))}
        </div>

        <div className="grid gap-4 md:grid-cols-2">
          {filteredPresets.map((preset) => (
            <div
              key={preset.key}
              className="flex flex-col justify-between rounded-xl border border-zinc-800/80 bg-[#111114] p-5"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 font-mono text-[10px] text-zinc-300">
                      {preset.category}
                    </span>
                    <h3 className="mt-2 text-sm font-semibold text-white">{preset.name}</h3>
                  </div>
                </div>
                <p className="mt-1 text-xs text-zinc-400">{preset.description}</p>
                <div className="mt-3 text-[11px] text-zinc-400">
                  Subject: <span className="font-mono text-zinc-200">{preset.subject_template}</span>
                </div>
                <pre className="mt-2 max-h-36 overflow-y-auto whitespace-pre-wrap rounded-lg border border-zinc-800 bg-zinc-950 p-3 font-mono text-[11px] text-zinc-300">
                  {preset.body_template}
                </pre>
              </div>

              <div className="mt-4 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => handleLoadPresetIntoEditor(preset)}
                  className="rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-200 hover:bg-zinc-800"
                >
                  Load in Editor
                </button>
                <button
                  type="button"
                  onClick={() => void handleInstallPreset(preset, false)}
                  className="rounded border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 hover:border-zinc-500"
                >
                  Add as Optional
                </button>
                <button
                  type="button"
                  onClick={() => void handleInstallPreset(preset, true)}
                  className="rounded bg-white px-2.5 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-zinc-200"
                >
                  Add &amp; Set Default
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
