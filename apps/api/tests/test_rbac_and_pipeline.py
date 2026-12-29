from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from app.schemas.common import ApplyMethod, JobSourceType, RemoteType
from app.sources.base import NormalizedJob


@pytest.mark.asyncio
async def test_auth_required_and_rbac_enforced(raw_client: AsyncClient) -> None:
    unauth = await raw_client.get("/api/v1/profile")
    assert unauth.status_code == 401

    # First user becomes admin
    admin_reg = await raw_client.post(
        "/api/v1/auth/register",
        json={"email": "admin@example.com", "password": "password123"},
    )
    assert admin_reg.status_code == 200
    assert admin_reg.json()["role"] == "admin"

    # Second user is standard user
    reg = await raw_client.post(
        "/api/v1/auth/register",
        json={"email": "regular@example.com", "password": "password123"},
    )
    assert reg.status_code == 200
    assert reg.json()["role"] == "user"
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    forbidden = await raw_client.get("/api/v1/auth/users", headers=headers)
    assert forbidden.status_code == 403

    forbidden_role = await raw_client.patch(
        f"/api/v1/auth/users/{reg.json()['user_id']}/role",
        headers=headers,
        json={"role": "admin"},
    )
    assert forbidden_role.status_code == 403

    # Admin can list users and promote user
    admin_headers = {"Authorization": f"Bearer {admin_reg.json()['access_token']}"}
    users_res = await raw_client.get("/api/v1/auth/users", headers=admin_headers)
    assert users_res.status_code == 200
    assert len(users_res.json()) == 2


@pytest.mark.asyncio
async def test_refresh_token_rotation_replay_and_logout(raw_client: AsyncClient) -> None:
    reg = await raw_client.post(
        "/api/v1/auth/register",
        json={"email": "tokens@example.com", "password": "password123"},
    )
    assert reg.status_code == 200
    body = reg.json()
    refresh_1 = body["refresh_token"]
    assert body["expires_in_seconds"] == 900

    # Passing refresh_token as Bearer access token must fail
    bad_bearer = await raw_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh_1}"}
    )
    assert bad_bearer.status_code == 401

    # Rotate refresh token
    rot = await raw_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert rot.status_code == 200
    refresh_2 = rot.json()["refresh_token"]
    assert refresh_2 != refresh_1

    # Reusing refresh_1 (replay) must fail and revoke refresh_2
    replay = await raw_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_1})
    assert replay.status_code == 401
    revoked_2 = await raw_client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_2})
    assert revoked_2.status_code == 401

    # Fresh login + logout revokes refresh token
    login = await raw_client.post(
        "/api/v1/auth/login",
        json={"email": "tokens@example.com", "password": "password123"},
    )
    refresh_3 = login.json()["refresh_token"]
    out = await raw_client.post("/api/v1/auth/logout", json={"refresh_token": refresh_3})
    assert out.status_code == 200
    after_logout = await raw_client.post(
        "/api/v1/auth/refresh", json={"refresh_token": refresh_3}
    )
    assert after_logout.status_code == 401


@pytest.mark.asyncio
async def test_subscriptions_and_autonomous_pipeline(client: AsyncClient) -> None:
    await client.put(
        "/api/v1/profile",
        json={
            "full_name": "Alex Rivera",
            "email": "alex@example.com",
            "location": "Remote",
            "skills": [{"name": "Python", "years": 5.0}],
            "summary": "Python backend engineer.",
        },
    )
    await client.patch(
        "/api/v1/auth/settings",
        json={"auto_apply_enabled": True, "daily_apply_limit": 10},
    )

    sub_res = await client.post(
        "/api/v1/subscriptions",
        json={
            "source_type": "remotive",
            "identifier": "python",
            "enabled": True,
        },
    )
    assert sub_res.status_code == 200
    sub_id = sub_res.json()["id"]

    mock_jobs = [
        NormalizedJob(
            source=JobSourceType.REMOTIVE,
            external_id="auto-rem-1",
            title="Senior Python Engineer",
            company="AutoCo",
            location="Worldwide",
            remote_type=RemoteType.REMOTE,
            url="https://autoco.example/jobs/1",
            apply_email="jobs@autoco.example",
            apply_method=ApplyMethod.AUTO_EMAIL,
            description="Python backend role.",
        )
    ]

    with (
        patch(
            "app.services.pipeline.RemotiveSource.fetch_jobs",
            new=AsyncMock(return_value=mock_jobs),
        ),
        patch("app.services.pipeline.JobicySource.fetch_jobs", new=AsyncMock(return_value=[])),
        patch("app.services.pipeline.ArbeitnowSource.fetch_jobs", new=AsyncMock(return_value=[])),
        patch("app.services.pipeline.RemoteOkSource.fetch_jobs", new=AsyncMock(return_value=[])),
        patch("app.services.pipeline.HimalayasSource.fetch_jobs", new=AsyncMock(return_value=[])),
        patch(
            "app.services.pipeline.HackerNewsHiringSource.fetch_jobs",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.pipeline.WorkingNomadsSource.fetch_jobs",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.pipeline.FreelancerSource.fetch_jobs",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.pipeline.CareerPortalSource.fetch_jobs",
            new=AsyncMock(return_value=[]),
        ),
    ):
        run_res = await client.post("/api/v1/pipeline/run")

    assert run_res.status_code == 200
    data = run_res.json()
    assert data["discovered_count"] >= 1
    assert data["auto_submitted_count"] >= 1

    toggle_res = await client.patch(f"/api/v1/subscriptions/{sub_id}/toggle")
    assert toggle_res.status_code == 200
    assert toggle_res.json()["enabled"] is False
