import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_multi_user_auth_and_isolation(client: AsyncClient) -> None:
    reg_a = await client.post(
        "/api/v1/auth/register",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert reg_a.status_code == 200
    token_a = reg_a.json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}

    reg_b = await client.post(
        "/api/v1/auth/register",
        json={"email": "bob@example.com", "password": "password123"},
    )
    assert reg_b.status_code == 200
    token_b = reg_b.json()["access_token"]
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Alice pastes a job; Bob must not see it
    paste_res = await client.post(
        "/api/v1/jobs/paste",
        headers=headers_a,
        json={
            "title": "Alice Secret Role",
            "company": "AliceCo",
            "raw_text": "Apply via jobs@aliceco.example",
        },
    )
    assert paste_res.status_code == 200

    alice_jobs = await client.get("/api/v1/jobs", headers=headers_a)
    bob_jobs = await client.get("/api/v1/jobs", headers=headers_b)
    assert len(alice_jobs.json()) == 1
    assert len(bob_jobs.json()) == 0

    # Login works
    login_a = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert login_a.status_code == 200
    assert login_a.json()["email"] == "alice@example.com"


@pytest.mark.asyncio
async def test_auto_apply_gates_and_daily_limit(client: AsyncClient) -> None:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": "auto@example.com", "password": "password123"},
    )
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.json()["auto_apply_enabled"] is False
    assert me.json()["daily_apply_limit"] == 10

    await client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "full_name": "Auto User",
            "email": "auto@example.com",
            "location": "Remote",
            "skills": [{"name": "Python", "years": 5.0}],
            "summary": "Python engineer.",
        },
    )

    # Create two email-based jobs
    for idx in (1, 2):
        await client.post(
            "/api/v1/jobs/paste",
            headers=headers,
            json={
                "title": f"Python Role {idx}",
                "company": f"Co{idx}",
                "raw_text": f"Remote Python role. Send resume to hr{idx}@co{idx}.example",
            },
        )

    await client.post("/api/v1/applications/match", headers=headers, json={"min_score": 0.1})
    apps = (await client.get("/api/v1/applications", headers=headers)).json()
    assert len(apps) == 2

    # Draft emails for both
    for app_item in apps:
        await client.post(
            f"/api/v1/applications/{app_item['id']}/draft-email",
            headers=headers,
            json={},
        )

    # With auto_apply disabled (default), nothing submits
    res_off = await client.post(
        "/api/v1/applications/auto-apply",
        headers=headers,
        json={"min_score": 0.1},
    )
    assert res_off.status_code == 200
    assert res_off.json()["submitted_count"] == 0
    assert res_off.json()["queued_for_review_count"] == 2
    assert "auto_apply_disabled" in res_off.json()["skipped_reasons"][0]

    # Enable auto-apply with daily_apply_limit = 1
    await client.patch(
        "/api/v1/auth/settings",
        headers=headers,
        json={"auto_apply_enabled": True, "daily_apply_limit": 1},
    )

    res_on = await client.post(
        "/api/v1/applications/auto-apply",
        headers=headers,
        json={"min_score": 0.1},
    )
    assert res_on.status_code == 200
    assert res_on.json()["submitted_count"] == 1
    assert res_on.json()["queued_for_review_count"] == 1
    assert "daily_limit_reached" in res_on.json()["skipped_reasons"][0]


@pytest.mark.asyncio
async def test_auto_apply_tech_only_blocks_non_tech_roles(raw_client: AsyncClient) -> None:
    reg = await raw_client.post(
        "/api/v1/auth/register",
        json={"email": "techonly@example.com", "password": "password123"},
    )
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    await raw_client.put(
        "/api/v1/profile",
        headers=headers,
        json={
            "full_name": "Tech Candidate",
            "headline": "Backend Developer",
            "email": "tech@example.com",
            "skills": [{"name": "Node.js", "years": 3.0}],
            "summary": "Node.js engineer.",
        },
    )
    await raw_client.patch(
        "/api/v1/auth/settings",
        headers=headers,
        json={
            "auto_apply_enabled": True,
            "daily_apply_limit": 10,
            "auto_apply_role_domains": ["tech"],
        },
    )
    await raw_client.post(
        "/api/v1/jobs/paste",
        headers=headers,
        json={
            "title": "Marketing Director",
            "company": "BrandCo",
            "raw_text": "Lead marketing campaigns. Apply: hr@brandco.example",
        },
    )
    await raw_client.post(
        "/api/v1/jobs/paste",
        headers=headers,
        json={
            "title": "Node.js Backend Developer",
            "company": "TechCo",
            "raw_text": "Node.js backend microservices. Apply: jobs@techco.example",
        },
    )

    await raw_client.post("/api/v1/applications/match", headers=headers, json={"min_score": 0.0})
    apps = (await raw_client.get("/api/v1/applications", headers=headers)).json()
    for item in apps:
        await raw_client.post(
            f"/api/v1/applications/{item['id']}/draft-email",
            headers=headers,
            json={},
        )

    res = await raw_client.post(
        "/api/v1/applications/auto-apply",
        headers=headers,
        json={"min_score": 0.0},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["submitted_count"] == 1
    assert any("role_domain_excluded" in reason for reason in data["skipped_reasons"])
