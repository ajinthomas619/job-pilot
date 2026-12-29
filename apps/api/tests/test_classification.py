import pytest
from httpx import AsyncClient

from app.schemas.common import RoleCategory, RoleDomain
from app.services.classification import classify_job_role


@pytest.mark.parametrize(
    ("title", "expected_domain", "expected_category"),
    [
        ("Senior Node.js Backend Developer", RoleDomain.TECH, RoleCategory.BACKEND),
        ("Full Stack Engineer (React + Node)", RoleDomain.TECH, RoleCategory.FULL_STACK),
        ("Frontend React / Next.js Developer", RoleDomain.TECH, RoleCategory.FRONTEND),
        ("Flutter Mobile App Developer", RoleDomain.TECH, RoleCategory.MOBILE),
        ("DevOps & Kubernetes SRE", RoleDomain.TECH, RoleCategory.DEVOPS_CLOUD),
        ("QA Automation Engineer (Playwright)", RoleDomain.TECH, RoleCategory.QA_TESTING),
        ("Senior AI / ML Engineer (LLM & RAG)", RoleDomain.TECH, RoleCategory.DATA_AI_ML),
        ("Application Security Engineer", RoleDomain.TECH, RoleCategory.SECURITY),
        ("Principal Software Architect", RoleDomain.TECH, RoleCategory.ARCHITECTURE_LEAD),
        ("Product UI/UX Designer", RoleDomain.TECH, RoleCategory.DESIGN_UX),
        ("Technical Product Manager", RoleDomain.TECH, RoleCategory.PRODUCT_MANAGEMENT),
        ("IT Support & Helpdesk Specialist", RoleDomain.TECH, RoleCategory.IT_SUPPORT),
        ("Business Development Representative", RoleDomain.NON_TECH, RoleCategory.SALES_BD),
        ("Marketing Director, APAC", RoleDomain.NON_TECH, RoleCategory.MARKETING),
        ("Remote Office Assistant", RoleDomain.NON_TECH, RoleCategory.OPERATIONS),
        ("Director, Revenue Accounting", RoleDomain.NON_TECH, RoleCategory.FINANCE_ACCOUNTING),
        ("Technical Recruiter / Talent Acquisition", RoleDomain.NON_TECH, RoleCategory.HR_RECRUITING),
        ("Customer Success Manager", RoleDomain.NON_TECH, RoleCategory.CUSTOMER_SUPPORT),
        ("Corporate Legal Counsel", RoleDomain.NON_TECH, RoleCategory.LEGAL_COMPLIANCE),
        ("Technical Content Writer", RoleDomain.NON_TECH, RoleCategory.CONTENT_WRITING),
        ("Principal Biostatistician", RoleDomain.NON_TECH, RoleCategory.HEALTHCARE_RESEARCH),
        ("Curriculum Instructor", RoleDomain.NON_TECH, RoleCategory.EDUCATION_TRAINING),
    ],
)
def test_classify_job_role_taxonomy(
    title: str, expected_domain: RoleDomain, expected_category: RoleCategory
) -> None:
    result = classify_job_role(title)
    assert result.domain == expected_domain
    assert result.category == expected_category


@pytest.mark.asyncio
async def test_applications_filter_by_role_domain_and_category(client: AsyncClient) -> None:
    await client.post(
        "/api/v1/jobs/paste",
        json={
            "title": "NestJS Backend Developer",
            "company": "TechCo",
            "raw_text": "Node.js NestJS microservices role. Apply: jobs@techco.example",
        },
    )
    await client.post(
        "/api/v1/jobs/paste",
        json={
            "title": "Performance Marketing Manager",
            "company": "GrowthCo",
            "raw_text": "Lead paid campaigns and SEO. Apply: jobs@growthco.example",
        },
    )

    tech_res = await client.get("/api/v1/applications?role_domain=tech&role_category=backend")
    assert tech_res.status_code == 200
    tech_titles = [item["job"]["title"] for item in tech_res.json()]
    assert tech_titles == ["NestJS Backend Developer"]

    non_tech_res = await client.get("/api/v1/applications?role_domain=non_tech")
    assert non_tech_res.status_code == 200
    non_tech_titles = [item["job"]["title"] for item in non_tech_res.json()]
    assert non_tech_titles == ["Performance Marketing Manager"]
