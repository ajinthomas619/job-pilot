"use client";

import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";

import { PageHeader } from "@/components/PageHeader";
import { StatusBanner } from "@/components/StatusBanner";
import {
  type CertificateRead,
  type EducationItem,
  type ProfileUpdate,
  type ResumeVersionRead,
  type ScreeningAnswerRead,
  type SkillExperienceItem,
  type WorkAuthorizationItem,
  type WorkExperienceItem,
  createCertificateApiV1ProfileCertificatesPost,
  createScreeningAnswerApiV1ProfileScreeningAnswersPost,
  deleteCertificateApiV1ProfileCertificatesCertIdDelete,
  deleteResumeApiV1ProfileResumesResumeIdDelete,
  deleteScreeningAnswerApiV1ProfileScreeningAnswersAnswerIdDelete,
  getProfileApiV1ProfileGet,
  listCertificatesApiV1ProfileCertificatesGet,
  listResumesApiV1ProfileResumesGet,
  listScreeningAnswersApiV1ProfileScreeningAnswersGet,
  resetProfileApiV1ProfileDelete,
  updateCertificateApiV1ProfileCertificatesCertIdPatch,
  updateProfileApiV1ProfilePut,
  updateResumeApiV1ProfileResumesResumeIdPatch,
  updateScreeningAnswerApiV1ProfileScreeningAnswersAnswerIdPatch,
  uploadResumeApiV1ProfileResumesPost,
  zCertificateCreate,
  zProfileUpdate,
  zScreeningAnswerCreate,
} from "@/lib/api";
import { validateWithZod } from "@/lib/validation";

export default function ProfilePage() {
  const [profileForm, setProfileForm] = useState<ProfileUpdate>({
    full_name: "",
    headline: "",
    years_of_experience: null,
    avatar_data_url: null,
    email: "",
    phone: "",
    location: "",
    target_regions: [],
    remote_only: false,
    relocation_ok: true,
    github_url: null,
    linkedin_url: null,
    portfolio_url: null,
    notice_period_days: null,
    current_salary: null,
    expected_salary_min: null,
    expected_salary_max: null,
    salary_currency: "USD",
    work_authorizations: [],
    skills: [],
    work_experiences: [],
    educations: [],
    summary: "",
  });
  const [regionsInput, setRegionsInput] = useState<string>("");
  const [newSkillName, setNewSkillName] = useState<string>("");
  const [newSkillYears, setNewSkillYears] = useState<number>(3);
  const [newAuthCountry, setNewAuthCountry] = useState<string>("");
  const [newAuthStatus, setNewAuthStatus] = useState<string>("");
  const [expCompany, setExpCompany] = useState<string>("");
  const [expRole, setExpRole] = useState<string>("");
  const [expStart, setExpStart] = useState<string>("");
  const [expEnd, setExpEnd] = useState<string>("");
  const [expHighlights, setExpHighlights] = useState<string>("");
  const [eduInstitution, setEduInstitution] = useState<string>("");
  const [eduDegree, setEduDegree] = useState<string>("");
  const [eduField, setEduField] = useState<string>("");
  const [eduEndYear, setEduEndYear] = useState<string>("");

  const [resumes, setResumes] = useState<ResumeVersionRead[]>([]);
  const [certificates, setCertificates] = useState<CertificateRead[]>([]);
  const [screeningAnswers, setScreeningAnswers] = useState<ScreeningAnswerRead[]>([]);
  const [resumeLabel, setResumeLabel] = useState<string>("Primary Resume");
  const [resumeFile, setResumeFile] = useState<File | null>(null);
  const [uploadingResume, setUploadingResume] = useState<boolean>(false);
  const [resumeFeedback, setResumeFeedback] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const avatarInputRef = useRef<HTMLInputElement | null>(null);
  const [certificateName, setCertificateName] = useState<string>("");
  const [certificateIssuer, setCertificateIssuer] = useState<string>("");
  const [answerKey, setAnswerKey] = useState<string>("");
  const [answerLabel, setAnswerLabel] = useState<string>("");
  const [answerText, setAnswerText] = useState<string>("");
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const loadInitialProfileData = useCallback(async () => {
    const [profileResponse, resumesResponse, certificatesResponse, answersResponse] =
      await Promise.all([
        getProfileApiV1ProfileGet(),
        listResumesApiV1ProfileResumesGet(),
        listCertificatesApiV1ProfileCertificatesGet(),
        listScreeningAnswersApiV1ProfileScreeningAnswersGet(),
      ]);

    if (profileResponse.data) {
      const profile = profileResponse.data;
      setProfileForm({
        full_name: profile.full_name,
        headline: profile.headline,
        years_of_experience: profile.years_of_experience,
        avatar_data_url: profile.avatar_data_url,
        email: profile.email,
        phone: profile.phone,
        location: profile.location,
        target_regions: profile.target_regions,
        remote_only: profile.remote_only,
        relocation_ok: profile.relocation_ok,
        github_url: profile.github_url,
        linkedin_url: profile.linkedin_url,
        portfolio_url: profile.portfolio_url,
        notice_period_days: profile.notice_period_days,
        current_salary: profile.current_salary,
        expected_salary_min: profile.expected_salary_min,
        expected_salary_max: profile.expected_salary_max,
        salary_currency: profile.salary_currency,
        work_authorizations: profile.work_authorizations,
        skills: profile.skills,
        work_experiences: profile.work_experiences,
        educations: profile.educations,
        summary: profile.summary,
      });
      setRegionsInput(profile.target_regions.join(", "));
    }
    if (resumesResponse.data) setResumes(resumesResponse.data);
    if (certificatesResponse.data) setCertificates(certificatesResponse.data);
    if (answersResponse.data) setScreeningAnswers(answersResponse.data);
  }, []);

  useEffect(() => {
    void loadInitialProfileData();
  }, [loadInitialProfileData]);

  const completenessScore = useMemo(() => {
    const checks = [
      Boolean(profileForm.full_name.trim()),
      Boolean(profileForm.email.trim()),
      Boolean((profileForm.location ?? "").trim()),
      Boolean((profileForm.summary ?? "").trim()),
      (profileForm.skills ?? []).length > 0,
      resumes.length > 0,
    ];
    return Math.round((checks.filter(Boolean).length / checks.length) * 100);
  }, [profileForm, resumes.length]);

  const handleAddSkill = () => {
    const trimmed = newSkillName.trim();
    if (!trimmed || newSkillYears < 0) return;
    const updatedSkills: SkillExperienceItem[] = [
      ...(profileForm.skills ?? []).filter(
        (item) => item.name.toLowerCase() !== trimmed.toLowerCase()
      ),
      { name: trimmed, years: newSkillYears },
    ];
    setProfileForm({ ...profileForm, skills: updatedSkills });
    setNewSkillName("");
  };

  const handleRemoveSkill = (skillName: string) => {
    setProfileForm({
      ...profileForm,
      skills: (profileForm.skills ?? []).filter((item) => item.name !== skillName),
    });
  };

  const handleAddWorkAuth = () => {
    if (!newAuthCountry.trim() || !newAuthStatus.trim()) return;
    const updated: WorkAuthorizationItem[] = [
      ...(profileForm.work_authorizations ?? []),
      { country: newAuthCountry.trim(), status: newAuthStatus.trim() },
    ];
    setProfileForm({ ...profileForm, work_authorizations: updated });
    setNewAuthCountry("");
    setNewAuthStatus("");
  };

  const handleAddWorkExperience = () => {
    if (!expCompany.trim() || !expRole.trim()) return;
    const nextItem: WorkExperienceItem = {
      company: expCompany.trim(),
      role: expRole.trim(),
      start_date: expStart.trim(),
      end_date: expEnd.trim(),
      location: "",
      highlights: expHighlights.trim(),
    };
    setProfileForm({
      ...profileForm,
      work_experiences: [...(profileForm.work_experiences ?? []), nextItem],
    });
    setExpCompany("");
    setExpRole("");
    setExpStart("");
    setExpEnd("");
    setExpHighlights("");
  };

  const handleRemoveWorkExperience = (index: number) => {
    setProfileForm({
      ...profileForm,
      work_experiences: (profileForm.work_experiences ?? []).filter((_, idx) => idx !== index),
    });
  };

  const handleAddEducation = () => {
    if (!eduInstitution.trim() || !eduDegree.trim()) return;
    const parsedYear = eduEndYear.trim() ? Number(eduEndYear.trim()) : null;
    const nextEdu: EducationItem = {
      institution: eduInstitution.trim(),
      degree: eduDegree.trim(),
      field_of_study: eduField.trim(),
      start_year: null,
      end_year: parsedYear && !Number.isNaN(parsedYear) ? parsedYear : null,
      grade: "",
    };
    setProfileForm({
      ...profileForm,
      educations: [...(profileForm.educations ?? []), nextEdu],
    });
    setEduInstitution("");
    setEduDegree("");
    setEduField("");
    setEduEndYear("");
  };

  const handleRemoveEducation = (index: number) => {
    setProfileForm({
      ...profileForm,
      educations: (profileForm.educations ?? []).filter((_, idx) => idx !== index),
    });
  };

  const initials = useMemo(() => {
    const parts = profileForm.full_name.trim().split(/\s+/).filter(Boolean);
    const first = parts[0] ?? "";
    if (!first) return "JP";
    if (parts.length === 1) return first.slice(0, 2).toUpperCase();
    const last = parts[parts.length - 1] ?? "";
    return `${first.charAt(0)}${last.charAt(0)}`.toUpperCase();
  }, [profileForm.full_name]);

  const handleAvatarSelected = (file: File | null) => {
    if (!file) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
      setStatusMessage("Profile icon must be a PNG, JPEG, or WebP image.");
      return;
    }
    if (file.size > 250 * 1024) {
      setStatusMessage("Profile icon must be under 250 KB.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === "string") {
        setProfileForm((prev) => ({ ...prev, avatar_data_url: reader.result as string }));
        setStatusMessage("Profile icon loaded. Click Save Profile to persist.");
      }
    };
    reader.readAsDataURL(file);
  };

  const handleResetProfile = async () => {
    setStatusMessage(null);
    try {
      const response = await resetProfileApiV1ProfileDelete();
      if (response.data) {
        const p = response.data;
        setProfileForm({
          full_name: p.full_name,
          headline: p.headline,
          years_of_experience: p.years_of_experience,
          avatar_data_url: p.avatar_data_url,
          email: p.email,
          phone: p.phone,
          location: p.location,
          target_regions: p.target_regions,
          remote_only: p.remote_only,
          relocation_ok: p.relocation_ok,
          github_url: p.github_url,
          linkedin_url: p.linkedin_url,
          portfolio_url: p.portfolio_url,
          notice_period_days: p.notice_period_days,
          current_salary: p.current_salary,
          expected_salary_min: p.expected_salary_min,
          expected_salary_max: p.expected_salary_max,
          salary_currency: p.salary_currency,
          work_authorizations: p.work_authorizations,
          skills: p.skills,
          work_experiences: p.work_experiences,
          educations: p.educations,
          summary: p.summary,
        });
        setRegionsInput("");
        setResumes([]);
        setCertificates([]);
        setScreeningAnswers([]);
        setStatusMessage("Candidate profile reset cleanly.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to reset profile.");
    }
  };

  const handleSetDefaultResume = async (resumeId: string) => {
    try {
      const response = await updateResumeApiV1ProfileResumesResumeIdPatch({
        path: { resume_id: resumeId },
        body: { is_default: true },
      });
      if (response.data) {
        setResumes((previous) =>
          previous.map((r) => ({ ...r, is_default: r.id === resumeId }))
        );
        setStatusMessage("Default resume updated.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to update default resume.");
    }
  };

  const handleDeleteResume = async (resumeId: string) => {
    try {
      const response = await deleteResumeApiV1ProfileResumesResumeIdDelete({
        path: { resume_id: resumeId },
      });
      if (response.data) {
        await loadInitialProfileData();
        setStatusMessage("Resume deleted.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to delete resume.");
    }
  };

  const handleDeleteCertificate = async (certId: string) => {
    try {
      const response = await deleteCertificateApiV1ProfileCertificatesCertIdDelete({
        path: { cert_id: certId },
      });
      if (response.data) {
        setCertificates((previous) => previous.filter((c) => c.id !== certId));
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to delete certificate.");
    }
  };

  const handleRenameCertificate = async (cert: CertificateRead) => {
    try {
      const response = await updateCertificateApiV1ProfileCertificatesCertIdPatch({
        path: { cert_id: cert.id },
        body: { name: cert.name, issuer: cert.issuer },
      });
      if (response.data) {
        setStatusMessage("Certificate saved.");
      }
    } catch (error) {
      setStatusMessage(error instanceof Error ? error.message : "Failed to update certificate.");
    }
  };

  const handleDeleteScreeningAnswer = async (answerId: string) => {
    try {
      const response = await deleteScreeningAnswerApiV1ProfileScreeningAnswersAnswerIdDelete({
        path: { answer_id: answerId },
      });
      if (response.data) {
        setScreeningAnswers((previous) => previous.filter((a) => a.id !== answerId));
      }
    } catch (error) {
      setStatusMessage(
        error instanceof Error ? error.message : "Failed to delete screening answer."
      );
    }
  };

  const handleUpdateScreeningAnswer = async (answer: ScreeningAnswerRead, nextText: string) => {
    if (!nextText.trim()) return;
    try {
      const response = await updateScreeningAnswerApiV1ProfileScreeningAnswersAnswerIdPatch({
        path: { answer_id: answer.id },
        body: { answer_text: nextText.trim() },
      });
      if (response.data) {
        const updated = response.data;
        setScreeningAnswers((previous) =>
          previous.map((item) => (item.id === updated.id ? updated : item))
        );
        setStatusMessage("Screening answer updated.");
      }
    } catch (error) {
      setStatusMessage(
        error instanceof Error ? error.message : "Failed to update screening answer."
      );
    }
  };

  const handleSaveProfile = async (event: FormEvent) => {
    event.preventDefault();
    setStatusMessage(null);
    const regions = regionsInput
      .split(",")
      .map((region) => region.trim())
      .filter(Boolean);

    const validation = validateWithZod(zProfileUpdate, {
      ...profileForm,
      target_regions: regions,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }

    const response = await updateProfileApiV1ProfilePut({ body: validation.data });
    if (response.data) {
      setStatusMessage("Profile & embedding updated.");
    } else {
      setStatusMessage("Failed to save profile (check salary range or fields).");
    }
  };

  const handleUploadResume = async (event: FormEvent) => {
    event.preventDefault();
    setStatusMessage(null);
    setResumeFeedback(null);
    const selectedFile = resumeFile ?? fileInputRef.current?.files?.[0] ?? null;
    if (!selectedFile) {
      setResumeFeedback("Please select a resume file first.");
      return;
    }
    if (!resumeLabel.trim()) {
      setResumeFeedback("Please provide a resume label.");
      return;
    }
    setUploadingResume(true);
    try {
      const response = await uploadResumeApiV1ProfileResumesPost({
        body: { label: resumeLabel.trim(), is_default: true, file: selectedFile },
      });
      if (response.data) {
        const uploaded = response.data;
        await loadInitialProfileData();
        const okMsg =
          uploaded.extracted_text.length > 0
            ? `Uploaded ${uploaded.file_name} and auto-filled your profile.`
            : `Uploaded ${uploaded.file_name}, but no readable text was found. Try a text-based PDF, .docx, or .txt.`;
        setStatusMessage(okMsg);
        setResumeFeedback(okMsg);
        setResumeFile(null);
        if (fileInputRef.current) {
          fileInputRef.current.value = "";
        }
      } else {
        setResumeFeedback("Failed to upload resume (server returned an error).");
      }
    } catch (error) {
      setResumeFeedback(
        error instanceof Error ? error.message : "Failed to upload resume."
      );
    } finally {
      setUploadingResume(false);
    }
  };

  const handleAddCertificate = async (event: FormEvent) => {
    event.preventDefault();
    const validation = validateWithZod(zCertificateCreate, {
      name: certificateName,
      issuer: certificateIssuer,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await createCertificateApiV1ProfileCertificatesPost({ body: validation.data });
    if (response.data) {
      const created = response.data;
      setCertificates((previous) => [created, ...previous]);
      setCertificateName("");
      setCertificateIssuer("");
    }
  };

  const handleAddScreeningAnswer = async (event: FormEvent) => {
    event.preventDefault();
    const validation = validateWithZod(zScreeningAnswerCreate, {
      question_key: answerKey,
      question_label: answerLabel,
      answer_text: answerText,
    });
    if (!validation.success) {
      setStatusMessage(validation.error);
      return;
    }
    const response = await createScreeningAnswerApiV1ProfileScreeningAnswersPost({
      body: validation.data,
    });
    if (response.data) {
      const created = response.data;
      setScreeningAnswers((previous) => [created, ...previous]);
      setAnswerKey("");
      setAnswerLabel("");
      setAnswerText("");
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Candidate Profile"
        description="Verified facts used for semantic matching, email slots, and form filling."
        actions={
          <div className="flex items-center gap-3 rounded-lg border border-zinc-800 bg-[#111114] px-3.5 py-2 text-xs">
            <span className="text-zinc-400">Completeness</span>
            <div className="h-2 w-24 overflow-hidden rounded-full bg-zinc-800">
              <div
                className="h-full bg-emerald-400 transition-all"
                style={{ width: `${completenessScore}%` }}
              />
            </div>
            <span className="font-mono font-semibold text-white tabular-nums">
              {completenessScore}%
            </span>
          </div>
        }
      />

      <StatusBanner message={statusMessage} />

      <section className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-800/80 bg-[#111114] p-6">
        <div className="flex items-center gap-4">
          {profileForm.avatar_data_url ? (
            <img
              src={profileForm.avatar_data_url}
              alt={profileForm.full_name || "Candidate"}
              className="h-16 w-16 rounded-full border border-zinc-700 object-cover"
            />
          ) : (
            <div className="flex h-16 w-16 items-center justify-center rounded-full border border-sky-700/60 bg-gradient-to-br from-sky-600/30 to-indigo-600/30 text-lg font-bold text-sky-200">
              {initials}
            </div>
          )}
          <div>
            <div className="text-base font-semibold text-white">
              {profileForm.full_name || "Unnamed Candidate"}
            </div>
            <div className="text-xs text-zinc-400">
              {profileForm.headline || "Add your role headline and years of experience below"}
              {profileForm.years_of_experience !== null &&
              profileForm.years_of_experience !== undefined
                ? ` · ${profileForm.years_of_experience} yrs exp`
                : ""}
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              <input
                ref={avatarInputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                className="hidden"
                onChange={(event) => handleAvatarSelected(event.target.files?.[0] ?? null)}
              />
              <button
                type="button"
                onClick={() => avatarInputRef.current?.click()}
                className="rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-zinc-200 hover:bg-zinc-800"
              >
                Upload Profile Icon
              </button>
              {profileForm.avatar_data_url && (
                <button
                  type="button"
                  onClick={() =>
                    setProfileForm((prev) => ({ ...prev, avatar_data_url: null }))
                  }
                  className="rounded border border-zinc-800 px-2.5 py-1 text-[11px] text-zinc-400 hover:text-rose-300"
                >
                  Remove Icon
                </button>
              )}
            </div>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void handleResetProfile()}
          className="rounded-lg border border-rose-900/70 bg-rose-950/40 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-900/50"
        >
          Reset Profile Data
        </button>
      </section>

      <form
        onSubmit={(event) => void handleSaveProfile(event)}
        className="space-y-6 rounded-xl border border-zinc-800/80 bg-[#111114] p-6"
      >
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <label className="block text-xs font-medium text-zinc-300">
            Full Name
            <input
              type="text"
              value={profileForm.full_name}
              onChange={(event) =>
                setProfileForm({ ...profileForm, full_name: event.target.value })
              }
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Professional Headline
            <input
              type="text"
              value={profileForm.headline ?? ""}
              onChange={(event) =>
                setProfileForm({ ...profileForm, headline: event.target.value })
              }
              placeholder="Product Engineer · Node.js, NestJS & TypeScript"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Years of Experience
            <input
              type="number"
              step="0.5"
              min={0}
              max={60}
              value={profileForm.years_of_experience ?? ""}
              onChange={(event) =>
                setProfileForm({
                  ...profileForm,
                  years_of_experience: event.target.value ? Number(event.target.value) : null,
                })
              }
              placeholder="2.5"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Email
            <input
              type="email"
              value={profileForm.email}
              onChange={(event) => setProfileForm({ ...profileForm, email: event.target.value })}
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Location
            <input
              type="text"
              value={profileForm.location ?? ""}
              onChange={(event) =>
                setProfileForm({ ...profileForm, location: event.target.value })
              }
              placeholder="Berlin, Toronto, Remote"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Target Regions
            <input
              type="text"
              value={regionsInput}
              onChange={(event) => setRegionsInput(event.target.value)}
              placeholder="Worldwide, EU, US, APAC"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Phone
            <input
              type="text"
              value={profileForm.phone ?? ""}
              onChange={(event) =>
                setProfileForm({ ...profileForm, phone: event.target.value })
              }
              placeholder="+91 98765 43210"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            GitHub URL
            <input
              type="url"
              value={profileForm.github_url ?? ""}
              onChange={(event) =>
                setProfileForm({ ...profileForm, github_url: event.target.value || null })
              }
              placeholder="https://github.com/username"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            LinkedIn URL
            <input
              type="url"
              value={profileForm.linkedin_url ?? ""}
              onChange={(event) =>
                setProfileForm({ ...profileForm, linkedin_url: event.target.value || null })
              }
              placeholder="https://linkedin.com/in/username"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Portfolio URL
            <input
              type="url"
              value={profileForm.portfolio_url ?? ""}
              onChange={(event) =>
                setProfileForm({ ...profileForm, portfolio_url: event.target.value || null })
              }
              placeholder="https://your-portfolio.dev"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Salary Currency
            <input
              type="text"
              value={profileForm.salary_currency ?? "USD"}
              onChange={(event) =>
                setProfileForm({ ...profileForm, salary_currency: event.target.value })
              }
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Current Salary ({profileForm.salary_currency ?? "USD"})
            <input
              type="number"
              min={0}
              value={profileForm.current_salary ?? ""}
              onChange={(event) =>
                setProfileForm({
                  ...profileForm,
                  current_salary: event.target.value ? Number(event.target.value) : null,
                })
              }
              placeholder="e.g. 1200000"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Expected Salary Min ({profileForm.salary_currency ?? "USD"})
            <input
              type="number"
              min={0}
              value={profileForm.expected_salary_min ?? ""}
              onChange={(event) =>
                setProfileForm({
                  ...profileForm,
                  expected_salary_min: event.target.value ? Number(event.target.value) : null,
                })
              }
              placeholder="e.g. 1500000"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Expected Salary Max ({profileForm.salary_currency ?? "USD"})
            <input
              type="number"
              min={0}
              value={profileForm.expected_salary_max ?? ""}
              onChange={(event) =>
                setProfileForm({
                  ...profileForm,
                  expected_salary_max: event.target.value ? Number(event.target.value) : null,
                })
              }
              placeholder="e.g. 2200000"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
          <label className="block text-xs font-medium text-zinc-300">
            Notice Period (Days)
            <input
              type="number"
              min={0}
              max={365}
              value={profileForm.notice_period_days ?? ""}
              onChange={(event) =>
                setProfileForm({
                  ...profileForm,
                  notice_period_days: event.target.value ? Number(event.target.value) : null,
                })
              }
              placeholder="30"
              className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
            />
          </label>
        </div>

        <div className="space-y-3 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-4">
          <div className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Work Experience
          </div>
          {(profileForm.work_experiences ?? []).length > 0 && (
            <ul className="space-y-2">
              {(profileForm.work_experiences ?? []).map((exp, idx) => (
                <li
                  key={`${exp.company}-${exp.role}-${idx}`}
                  className="flex flex-wrap items-start justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs"
                >
                  <div>
                    <div className="font-semibold text-white">
                      {exp.role} · <span className="text-sky-400">{exp.company}</span>
                    </div>
                    {(exp.start_date || exp.end_date) && (
                      <div className="text-[11px] text-zinc-400">
                        {exp.start_date} – {exp.end_date || "Present"}
                      </div>
                    )}
                    {exp.highlights && (
                      <p className="mt-1 text-zinc-300">{exp.highlights}</p>
                    )}
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRemoveWorkExperience(idx)}
                    className="text-[11px] text-rose-400 hover:text-rose-300"
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
            <input
              type="text"
              value={expCompany}
              onChange={(event) => setExpCompany(event.target.value)}
              placeholder="Company (e.g. Carestack)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="text"
              value={expRole}
              onChange={(event) => setExpRole(event.target.value)}
              placeholder="Role (e.g. Product Engineer)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="text"
              value={expStart}
              onChange={(event) => setExpStart(event.target.value)}
              placeholder="Start (e.g. Jan 2023)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="text"
              value={expEnd}
              onChange={(event) => setExpEnd(event.target.value)}
              placeholder="End (e.g. Present)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              type="text"
              value={expHighlights}
              onChange={(event) => setExpHighlights(event.target.value)}
              placeholder="Key achievements (e.g. Built event-driven microservices & migrated legacy stack)"
              className="flex-1 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <button
              type="button"
              onClick={handleAddWorkExperience}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
            >
              + Add Experience
            </button>
          </div>
        </div>

        <div className="space-y-3 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-4">
          <div className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Education
          </div>
          {(profileForm.educations ?? []).length > 0 && (
            <ul className="space-y-2">
              {(profileForm.educations ?? []).map((edu, idx) => (
                <li
                  key={`${edu.institution}-${edu.degree}-${idx}`}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-xs"
                >
                  <div>
                    <span className="font-semibold text-white">{edu.degree}</span>
                    {edu.field_of_study ? ` (${edu.field_of_study})` : ""} —{" "}
                    <span className="text-sky-400">{edu.institution}</span>
                    {edu.end_year ? ` · ${edu.end_year}` : ""}
                  </div>
                  <button
                    type="button"
                    onClick={() => handleRemoveEducation(idx)}
                    className="text-[11px] text-rose-400 hover:text-rose-300"
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
          )}
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
            <input
              type="text"
              value={eduInstitution}
              onChange={(event) => setEduInstitution(event.target.value)}
              placeholder="Institution / University"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white lg:col-span-2"
            />
            <input
              type="text"
              value={eduDegree}
              onChange={(event) => setEduDegree(event.target.value)}
              placeholder="Degree (e.g. B.Tech)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="text"
              value={eduField}
              onChange={(event) => setEduField(event.target.value)}
              placeholder="Field (e.g. Computer Science)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <div className="flex gap-2">
              <input
                type="number"
                min={1950}
                max={2100}
                value={eduEndYear}
                onChange={(event) => setEduEndYear(event.target.value)}
                placeholder="Year"
                className="w-20 rounded-lg border border-zinc-800 bg-zinc-950 px-2 py-1.5 text-xs text-white"
              />
              <button
                type="button"
                onClick={handleAddEducation}
                className="flex-1 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
              >
                + Add
              </button>
            </div>
          </div>
        </div>

        <div className="space-y-2">
          <div className="text-xs font-medium text-zinc-300">Skills &amp; Experience</div>
          <div className="flex flex-wrap gap-2">
            {(profileForm.skills ?? []).map((skill) => (
              <span
                key={skill.name}
                className="inline-flex items-center gap-1.5 rounded-full border border-zinc-700 bg-zinc-900 px-3 py-1 text-xs text-zinc-200"
              >
                {skill.name}
                <span className="font-mono text-sky-400">{skill.years}y</span>
                <button
                  type="button"
                  onClick={() => handleRemoveSkill(skill.name)}
                  className="text-zinc-500 hover:text-rose-400"
                >
                  ×
                </button>
              </span>
            ))}
          </div>
          <div className="flex flex-wrap gap-2 pt-1">
            <input
              type="text"
              value={newSkillName}
              onChange={(event) => setNewSkillName(event.target.value)}
              placeholder="Skill (e.g. Python)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="number"
              min={0}
              max={60}
              step={0.5}
              value={newSkillYears}
              onChange={(event) => setNewSkillYears(Number(event.target.value))}
              className="w-24 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <button
              type="button"
              onClick={handleAddSkill}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
            >
              + Add Skill
            </button>
          </div>
        </div>

        <div className="space-y-2">
          <div className="text-xs font-medium text-zinc-300">Work Authorizations</div>
          <div className="flex flex-wrap gap-2">
            {(profileForm.work_authorizations ?? []).map((auth, idx) => (
              <span
                key={`${auth.country}-${idx}`}
                className="rounded-full border border-zinc-700 bg-zinc-900 px-3 py-1 text-xs text-zinc-200"
              >
                {auth.country}: <span className="text-emerald-400">{auth.status}</span>
              </span>
            ))}
          </div>
          <div className="flex flex-wrap gap-2 pt-1">
            <input
              type="text"
              value={newAuthCountry}
              onChange={(event) => setNewAuthCountry(event.target.value)}
              placeholder="Country / Region (e.g. EU, US)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="text"
              value={newAuthStatus}
              onChange={(event) => setNewAuthStatus(event.target.value)}
              placeholder="Status (e.g. Citizen, Visa Required)"
              className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <button
              type="button"
              onClick={handleAddWorkAuth}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
            >
              + Add Auth
            </button>
          </div>
        </div>

        <label className="flex items-center gap-2 text-xs text-zinc-300">
          <input
            type="checkbox"
            checked={profileForm.remote_only ?? false}
            onChange={(event) =>
              setProfileForm({ ...profileForm, remote_only: event.target.checked })
            }
          />
          Remote-only roles (hard filter)
        </label>

        <label className="block text-xs font-medium text-zinc-300">
          Executive Summary
          <textarea
            rows={3}
            value={profileForm.summary ?? ""}
            onChange={(event) => setProfileForm({ ...profileForm, summary: event.target.value })}
            className="mt-1.5 w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white focus:border-sky-500 focus:outline-none"
          />
        </label>

        <button
          type="submit"
          className="rounded-lg bg-white px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-zinc-200"
        >
          Save Profile
        </button>
      </form>

      <div className="grid gap-6 md:grid-cols-2">
        <section className="space-y-3 rounded-xl border border-zinc-800/80 bg-[#111114] p-5">
          <h2 className="text-sm font-semibold text-white">Resumes (PDF Text Extracted)</h2>
          <form onSubmit={(event) => void handleUploadResume(event)} className="space-y-2.5">
            <input
              type="text"
              value={resumeLabel}
              onChange={(event) => setResumeLabel(event.target.value)}
              placeholder="Resume label"
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,.txt,.doc,.docx"
              onChange={(event) => setResumeFile(event.target.files?.[0] ?? null)}
              className="block w-full text-xs text-zinc-400"
            />
            <button
              type="submit"
              disabled={uploadingResume}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
            >
              {uploadingResume ? "Uploading..." : "Upload Resume"}
            </button>
            {resumeFeedback && (
              <p className="text-xs text-sky-300">{resumeFeedback}</p>
            )}
          </form>
          <ul className="space-y-1.5 text-xs text-zinc-300">
            {resumes.map((resume) => (
              <li
                key={resume.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded border border-zinc-800/80 bg-zinc-950 px-3 py-2"
              >
                <span>
                  {resume.label} ({resume.file_name})
                </span>
                <div className="flex items-center gap-2">
                  {resume.is_default ? (
                    <span className="font-mono text-[10px] text-emerald-400">DEFAULT</span>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void handleSetDefaultResume(resume.id)}
                      className="text-[11px] text-sky-400 hover:text-sky-300"
                    >
                      Set Default
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleDeleteResume(resume.id)}
                    className="text-[11px] text-rose-400 hover:text-rose-300"
                  >
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>

        <section className="space-y-3 rounded-xl border border-zinc-800/80 bg-[#111114] p-5">
          <h2 className="text-sm font-semibold text-white">Certificates</h2>
          <form onSubmit={(event) => void handleAddCertificate(event)} className="flex gap-2">
            <input
              type="text"
              value={certificateName}
              onChange={(event) => setCertificateName(event.target.value)}
              placeholder="Certificate name"
              className="flex-1 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <input
              type="text"
              value={certificateIssuer}
              onChange={(event) => setCertificateIssuer(event.target.value)}
              placeholder="Issuer"
              className="flex-1 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <button
              type="submit"
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
            >
              Add
            </button>
          </form>
          <ul className="space-y-1.5 text-xs text-zinc-300">
            {certificates.map((certificate) => (
              <li
                key={certificate.id}
                className="flex items-center justify-between gap-2 rounded border border-zinc-800/80 bg-zinc-950 px-3 py-2"
              >
                <span>
                  {certificate.name} — <span className="text-zinc-400">{certificate.issuer}</span>
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleRenameCertificate(certificate)}
                    className="text-[11px] text-zinc-400 hover:text-white"
                  >
                    Verify
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleDeleteCertificate(certificate.id)}
                    className="text-[11px] text-rose-400 hover:text-rose-300"
                  >
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      </div>

      <section className="space-y-3 rounded-xl border border-zinc-800/80 bg-[#111114] p-5">
        <h2 className="text-sm font-semibold text-white">Saved Screening Answers</h2>
        <form
          onSubmit={(event) => void handleAddScreeningAnswer(event)}
          className="grid gap-2 sm:grid-cols-3"
        >
          <input
            type="text"
            value={answerKey}
            onChange={(event) => setAnswerKey(event.target.value)}
            placeholder="Key (e.g. notice_period)"
            className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
          />
          <input
            type="text"
            value={answerLabel}
            onChange={(event) => setAnswerLabel(event.target.value)}
            placeholder="Question label"
            className="rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
          />
          <div className="flex gap-2">
            <input
              type="text"
              value={answerText}
              onChange={(event) => setAnswerText(event.target.value)}
              placeholder="Answer"
              className="flex-1 rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-white"
            />
            <button
              type="submit"
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
            >
              Save
            </button>
          </div>
        </form>
        <ul className="space-y-1.5 text-xs text-zinc-300">
          {screeningAnswers.map((answer) => (
            <li
              key={answer.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded border border-zinc-800/80 bg-zinc-950 px-3 py-2"
            >
              <span>
                <span className="font-mono text-sky-400">{answer.question_key}</span>:{" "}
                {answer.answer_text}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    const updated = window.prompt("Update answer:", answer.answer_text);
                    if (updated !== null) {
                      void handleUpdateScreeningAnswer(answer, updated);
                    }
                  }}
                  className="text-[11px] text-sky-400 hover:text-sky-300"
                >
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => void handleDeleteScreeningAnswer(answer.id)}
                  className="text-[11px] text-rose-400 hover:text-rose-300"
                >
                  Delete
                </button>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
