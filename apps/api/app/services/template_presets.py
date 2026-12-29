from dataclasses import dataclass

from app.schemas.template import PresetEmailTemplateRead


@dataclass(frozen=True)
class _PresetSpec:
    key: str
    name: str
    category: str
    description: str
    subject_template: str
    body_template: str


_PRESETS: tuple[_PresetSpec, ...] = (
    _PresetSpec(
        key="product-engineer-saas",
        name="Product Engineer — SaaS & Microservices",
        category="Backend & Full-Stack",
        description="Human-written cover email blending your headline, years of experience, recent companies, work highlights, and full-stack skills.",
        subject_template="Application for {{ job_title }} at {{ company }} - {{ full_name }}",
        body_template=(
            "I am writing to express my interest in the {{ job_title }} position at {{ company }}. "
            "{% if headline and years_of_experience %}As a {{ headline }} with over {{ years_of_experience }} years of experience, "
            "{% elif headline %}As a {{ headline }}, {% endif %}"
            "{{ why_fit_snippet }} "
            "{% if recent_companies %}In my recent roles at {{ recent_companies }}, I focused on {{ experience_prose }}. {% endif %}"
            "{% if natural_skills_prose %}I am comfortable working across the full stack, with proficiency in {{ natural_skills_prose }}.{% endif %}\n\n"
            "I have attached my resume, which provides further detail on my professional experience "
            "and technical skills. I would welcome the opportunity to discuss how my background in "
            "backend architecture and system design can contribute to your team.\n\n"
            "Thank you for your time and consideration.\n\n"
            "Sincerely,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="nodejs-nestjs-backend",
        name="Node.js / NestJS / TypeScript Specialist",
        category="Backend & Full-Stack",
        description="Natural, conversational pitch for Node.js, NestJS, and TypeScript roles using your recent companies and stack.",
        subject_template="Application for {{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Hello {{ company }} team,\n\n"
            "I am writing to express my interest in the {{ job_title }} position at {{ company }}. "
            "{% if headline and years_of_experience %}As a {{ headline }} with over {{ years_of_experience }} years of experience, "
            "{% endif %}I have built a strong foundation in architecting scalable SaaS platforms using {{ top_skills }}. "
            "{% if recent_companies %}In my recent roles at {{ recent_companies }}, I worked on {{ experience_prose }}. {% endif %}"
            "{% if natural_skills_prose %}Across the full stack, I also work comfortably with {{ natural_skills_prose }}.{% endif %}\n\n"
            "I have attached my resume for further detail on my experience and technical skills, and I would "
            "welcome the chance to discuss how I can contribute to your engineering team.\n\n"
            "Thank you for your time and consideration.\n\n"
            "Sincerely,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="fullstack-saas-product",
        name="Full-Stack SaaS Product Engineer",
        category="Backend & Full-Stack",
        description="Balanced end-to-end product engineering email referencing recent roles and full-stack capabilities.",
        subject_template="{{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Hi {{ company }} team,\n\n"
            "I am reaching out regarding the {{ job_title }} opening at {{ company }}. "
            "{{ why_fit_snippet }} "
            "{% if recent_companies %}Most recently at {{ recent_companies }}, I spent my time {{ experience_prose }}. {% endif %}"
            "{% if natural_skills_prose %}I enjoy owning features end-to-end across {{ natural_skills_prose }}.{% endif %}\n\n"
            "I have attached my resume and would love to connect to discuss how my product engineering "
            "background aligns with what you are building.\n\n"
            "Best regards,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="fresher-graduate-engineer",
        name="Fresher / Entry-Level & Graduate Engineer",
        category="Entry-Level & Freshers",
        description="Natural, enthusiastic graduate email highlighting education, projects, and core technical skills.",
        subject_template="Application for {{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Dear {{ company }} Hiring Team,\n\n"
            "I am writing to express my interest in the {{ job_title }} position at {{ company }}. "
            "{% if education_summary %}Having completed my {{ education_summary }}, {% endif %}"
            "{{ why_fit_snippet }} "
            "{% if natural_skills_prose %}I have hands-on project experience with {{ natural_skills_prose }}.{% endif %}\n\n"
            "I have attached my resume with further details on my academic background and projects. "
            "I would welcome the opportunity to learn, contribute, and grow with the engineering team at {{ company }}.\n\n"
            "Thank you for your time and consideration.\n\n"
            "Sincerely,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="concise-4-line-pitch",
        name="Concise Founder / Hiring Manager Pitch",
        category="Startup & High-Signal",
        description="Short, natural 4-line note for busy founders and engineering leads.",
        subject_template="{{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Hi {{ company }} team,\n\n"
            "I am applying for the {{ job_title }} role. {{ why_fit_snippet }} "
            "{% if recent_companies %}Most recently at {{ recent_companies }}, I worked on {{ experience_prose }}.{% endif %}\n\n"
            "I have attached my resume and would be glad to chat anytime.\n\n"
            "Best,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="yc-startup-founding",
        name="YC / Early-Stage Founding Engineer",
        category="Startup & High-Signal",
        description="Emphasizes ownership, shipping speed, and 0-to-1 product engineering.",
        subject_template="Interested in {{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Hello {{ company }} team,\n\n"
            "I came across your opening for {{ job_title }} and wanted to reach out directly. "
            "{{ why_fit_snippet }}\n\n"
            "I thrive in fast-moving product teams where engineers own architecture, shipping velocity, "
            "and reliability together. Skills: {{ skills_summary }}.\n\n"
            "I have attached my resume and can be reached at {{ email }}.\n\n"
            "Best,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="microservices-architecture",
        name="Event-Driven Microservices & Scale",
        category="Backend & Full-Stack",
        description="Highlights distributed systems, queues, high-throughput APIs, and reliability.",
        subject_template="Application: {{ job_title }} (Microservices & Backend) — {{ full_name }}",
        body_template=(
            "Dear {{ company }} Engineering Team,\n\n"
            "I am applying for the {{ job_title }} position at {{ company }}. "
            "My recent work focuses on designing event-driven microservices, optimizing database "
            "workloads, and ensuring fault-tolerant production systems.\n\n"
            "{{ why_fit_snippet }}\n\n"
            "Technical background: {{ skills_summary }}.\n"
            "Please find my resume attached. I would love to discuss your backend roadmap.\n\n"
            "Sincerely,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="legacy-migration-specialist",
        name="Legacy Modernization & Refactoring",
        category="Backend & Full-Stack",
        description="Focuses on migrating monoliths/legacy codebases to modern typed stacks.",
        subject_template="{{ job_title }} at {{ company }} — System Modernization Experience",
        body_template=(
            "Hello {{ company }} Team,\n\n"
            "I am writing to apply for the {{ job_title }} role at {{ company }}. "
            "Alongside greenfield feature delivery, I have hands-on experience migrating legacy "
            "systems to modern, strongly typed stacks with zero-downtime rollouts.\n\n"
            "{{ why_fit_snippet }}\n\n"
            "Skills: {{ skills_summary }}.\n"
            "My resume is attached for your consideration.\n\n"
            "Best regards,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="remote-async-global",
        name="Remote / Async Global Team",
        category="Remote & International",
        description="Emphasizes clear written communication, autonomy, and async collaboration.",
        subject_template="Remote {{ job_title }} Application — {{ full_name }}",
        body_template=(
            "Hello {{ company }} Team,\n\n"
            "I am excited to apply for the {{ job_title }} position at {{ company }}. "
            "Working from {{ location }}, I am experienced in asynchronous collaboration, "
            "clear technical documentation, and autonomous delivery.\n\n"
            "{{ why_fit_snippet }}\n\n"
            "Key skills: {{ skills_summary }}.\n"
            "I have attached my resume and look forward to speaking with you.\n\n"
            "Best regards,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="international-relocation-gcc",
        name="UAE / GCC & International Relocation",
        category="Remote & International",
        description="Built for UAE, Gulf, Singapore, Europe, and Australia roles with notice period, experience, and salary expectation slots.",
        subject_template="Application for {{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Dear {{ company }} Recruitment Team,\n\n"
            "I am writing to apply for the {{ job_title }} role at {{ company }}. "
            "{% if recent_companies %}Most recently with {{ recent_companies }}, {% endif %}"
            "{{ why_fit_snippet }}\n\n"
            "Technical stack: {{ skills_summary }}.\n"
            "Current location: {{ location }}"
            "{% if notice_period_days %} | Notice period: {{ notice_period_days }} days{% endif %}"
            "{% if expected_salary %} | Expected compensation: {{ expected_salary }}{% endif %}.\n\n"
            "I have attached my resume and would welcome the opportunity to interview for this role.\n\n"
            "Sincerely,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="senior-system-design",
        name="Senior / Lead System Design Pitch",
        category="Leadership & Senior",
        description="Emphasizes technical leadership, code quality, mentoring, and architecture.",
        subject_template="{{ job_title }} Application — {{ full_name }}",
        body_template=(
            "Dear {{ company }} Hiring Team,\n\n"
            "I am applying for the {{ job_title }} opportunity at {{ company }}. "
            "{{ why_fit_snippet }}\n\n"
            "In addition to hands-on implementation ({{ skills_summary }}), I care deeply about "
            "clean architecture, automated testing, maintainability, and mentoring teammates.\n\n"
            "My resume is attached. Thank you for considering my application.\n\n"
            "Best regards,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="ai-llm-automation",
        name="AI / LLM & Workflow Automation",
        category="Specialized",
        description="For AI engineering, agentic workflows, RAG, and automation platform roles.",
        subject_template="{{ job_title }} at {{ company }} — AI & Backend Engineering",
        body_template=(
            "Hi {{ company }} Team,\n\n"
            "I am writing to apply for the {{ job_title }} position at {{ company }}. "
            "{{ why_fit_snippet }}\n\n"
            "I combine strong backend engineering fundamentals ({{ skills_summary }}) with practical "
            "experience building reliable, production-grade automation and data pipelines.\n\n"
            "Resume attached—happy to share architecture examples during a call.\n\n"
            "Best,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="devops-cloud-platform",
        name="Platform / Cloud & DevOps Engineer",
        category="Specialized",
        description="Highlights containers, CI/CD, observability, and infrastructure reliability.",
        subject_template="Application for {{ job_title }} — {{ full_name }}",
        body_template=(
            "Hello {{ company }} Infrastructure Team,\n\n"
            "I am applying for the {{ job_title }} role at {{ company }}. "
            "{{ why_fit_snippet }}\n\n"
            "My experience covers {{ skills_summary }}, containerized deployments, CI/CD automation, "
            "and production reliability.\n\n"
            "I have attached my resume and look forward to hearing from you.\n\n"
            "Best regards,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="freelance-contract-proposal",
        name="Freelance / Contract Technical Proposal",
        category="Freelance & Consulting",
        description="Designed for contract, Upwork/Freelancer-style, or fractional engineering engagements.",
        subject_template="Proposal for {{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Hello {{ company }} Team,\n\n"
            "I saw your requirement for {{ job_title }} and would love to support your team on a "
            "contract basis. {{ why_fit_snippet }}\n\n"
            "Relevant stack: {{ skills_summary }}.\n"
            "I focus on clear milestones, clean maintainable code, and fast turnaround. "
            "My resume is attached, and I am available to discuss scope anytime at {{ email }}.\n\n"
            "Best regards,\n"
            "{{ full_name }}"
        ),
    ),
    _PresetSpec(
        key="frontend-ui-craft",
        name="Frontend / TypeScript & UI Engineer",
        category="Backend & Full-Stack",
        description="Focuses on React, Vue, Next.js, TypeScript strictness, and UI performance.",
        subject_template="{{ job_title }} Application — {{ full_name }}",
        body_template=(
            "Hi {{ company }} Team,\n\n"
            "I am excited to apply for the {{ job_title }} position at {{ company }}. "
            "{{ why_fit_snippet }}\n\n"
            "I care about type-safe frontend architecture, smooth UX performance, and clean component "
            "design ({{ skills_summary }}). Please find my resume attached.\n\n"
            "Best,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="warm-referral-outreach",
        name="Direct / Warm Outreach to Engineering Lead",
        category="Outreach & Follow-Up",
        description="Conversational direct email to an engineering manager or CTO.",
        subject_template="Quick question + application for {{ job_title }} at {{ company }}",
        body_template=(
            "Hi {{ company }} Team,\n\n"
            "I noticed the {{ job_title }} opening at {{ company }} and wanted to introduce myself. "
            "{{ why_fit_snippet }}\n\n"
            "My background includes {{ skills_summary }}. I have attached my resume—if you are still "
            "reviewing candidates, I would appreciate 15 minutes to connect.\n\n"
            "Thanks,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
    _PresetSpec(
        key="post-application-followup",
        name="7-Day Application Follow-Up",
        category="Outreach & Follow-Up",
        description="Polite follow-up email for applications submitted earlier.",
        subject_template="Following up: {{ job_title }} at {{ company }} — {{ full_name }}",
        body_template=(
            "Hello {{ company }} Hiring Team,\n\n"
            "I hope your week is going well. I recently applied for the {{ job_title }} position "
            "at {{ company }} and wanted to briefly reiterate my strong interest.\n\n"
            "{{ why_fit_snippet }}\n\n"
            "I have re-attached my resume for convenience and remain very excited about the opportunity "
            "to contribute ({{ skills_summary }}).\n\n"
            "Thank you again for your time,\n"
            "{{ full_name }}\n"
            "{{ email }}"
        ),
    ),
)


def list_preset_templates() -> list[PresetEmailTemplateRead]:
    """Return the curated catalog of predefined email templates."""
    return [
        PresetEmailTemplateRead(
            key=preset.key,
            name=preset.name,
            category=preset.category,
            description=preset.description,
            subject_template=preset.subject_template,
            body_template=preset.body_template,
        )
        for preset in _PRESETS
    ]
