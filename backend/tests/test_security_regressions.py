"""Regression tests for the security/fase1-remediacion fixes.

Covers: stale-JWT authorization freshness (role/deactivation), session
invalidation after password change, cross-tenant reference rejection in
contacts and opportunities, and validation errors not echoing secrets.
"""
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import helpers as h  # noqa: E402
from core.database import SessionLocal  # noqa: E402
from core.security import create_access_token, hash_password  # noqa: E402

PASSWORD = "Password123!"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _seed_login_user(db, org_id: str) -> tuple[str, str]:
    """Insert an active user with a real password; returns (user_id, email)."""
    user_id = str(uuid4())
    email = f"{uuid4().hex[:8]}@sec.mx"
    now = datetime.now(UTC)
    db.execute(
        sa.text(
            "INSERT INTO users (id, organization_id, email, email_normalized, full_name, "
            "password_hash, role, is_active, created_at, updated_at) "
            "VALUES (:i, :o, :e, :en, :n, :p, 'admin', 1, :t, :t)"
        ),
        {"i": user_id, "o": org_id, "e": email, "en": email.lower(),
         "n": "Sec User", "p": hash_password(PASSWORD), "t": now},
    )
    db.commit()
    return user_id, email


# ── JWT authorization freshness ────────────────────────────────────────


def test_stale_admin_token_loses_privileges_after_role_downgrade(client):
    """A token minted as admin must not keep admin rights after the DB role drops."""
    db = SessionLocal()
    org_id = h.insert_org(db)
    user_id = h.insert_user(db, org_id, role="asesor")
    db.commit()
    db.close()

    # Valid signature, but claims role=admin while the database says asesor.
    forged = create_access_token(subject=user_id, organization_id=org_id, role="admin")

    # Identity endpoint still works (token is valid).
    resp = client.get("/api/v1/users/me", headers=_auth(forged))
    assert resp.status_code == 200, resp.text

    # Privileged write must be evaluated against the CURRENT db role (403),
    # not the stale admin claim in the token (which would yield 201/403-less).
    resp = client.post(
        "/api/v1/users",
        json={"email": f"{uuid4().hex[:8]}@sec.mx", "full_name": "New User",
              "password": "Password123!", "role": "asesor"},
        headers=_auth(forged),
    )
    assert resp.status_code == 403, resp.text


def test_token_of_deactivated_user_is_rejected(client):
    db = SessionLocal()
    org_id = h.insert_org(db)
    user_id = h.insert_user(db, org_id, role="admin")
    db.commit()
    token = create_access_token(subject=user_id, organization_id=org_id, role="admin")

    # Deactivate after issuance; raw SQL so updated_at is untouched.
    db.execute(sa.text("UPDATE users SET is_active = 0 WHERE id = :i"), {"i": user_id})
    db.commit()
    db.close()

    resp = client.get("/api/v1/contacts", headers=_auth(token))
    assert resp.status_code == 401, resp.text


def test_password_change_invalidates_existing_token(client):
    db = SessionLocal()
    org_id = h.insert_org(db)
    user_id, email = _seed_login_user(db, org_id)
    slug = db.execute(
        sa.text("SELECT slug FROM organizations WHERE id = :i"), {"i": org_id}
    ).scalar()
    db.close()

    login = client.post(
        "/api/v1/users/login",
        json={"organization_slug": slug, "email": email, "password": PASSWORD},
    )
    assert login.status_code == 200, login.text
    old_token = login.cookies.get("access_token")
    assert old_token

    # updated_at is compared at whole-second precision, so let the second roll.
    time.sleep(1.1)

    resp = client.post(
        "/api/v1/users/me/password",
        json={"current_password": PASSWORD, "new_password": "NewPassword123!"},
        headers=_auth(old_token),
    )
    assert resp.status_code == 200, resp.text

    # The pre-change token must now be dead, even though its signature is fine.
    resp = client.get("/api/v1/users/me", headers=_auth(old_token))
    assert resp.status_code == 401, resp.text


# ── Cross-tenant reference rejection ───────────────────────────────────


def test_contact_create_rejects_cross_tenant_company(client):
    db = SessionLocal()
    org_a = h.insert_org(db, "Org A")
    org_b = h.insert_org(db, "Org B")
    user_a = h.insert_user(db, org_a, role="admin")
    foreign_company = h.insert_company(db, org_b, "Foreign Co")
    own_company = h.insert_company(db, org_a, "Own Co")
    db.commit()
    db.close()
    token = create_access_token(subject=user_a, organization_id=org_a, role="admin")

    resp = client.post(
        "/api/v1/contacts",
        json={"first_name": "Cross", "company_id": foreign_company},
        headers=_auth(token),
    )
    assert resp.status_code == 404, resp.text

    resp = client.post(
        "/api/v1/contacts",
        json={"first_name": "Owned", "company_id": own_company},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text


def test_contact_update_rejects_cross_tenant_assigned_user(client):
    db = SessionLocal()
    org_a = h.insert_org(db, "Org A")
    org_b = h.insert_org(db, "Org B")
    user_a = h.insert_user(db, org_a, role="admin")
    foreign_user = h.insert_user(db, org_b, role="asesor")
    contact_a = h.insert_contact(db, org_a)
    db.commit()
    db.close()
    token = create_access_token(subject=user_a, organization_id=org_a, role="admin")

    resp = client.patch(
        f"/api/v1/contacts/{contact_a}",
        json={"assigned_user_id": foreign_user},
        headers=_auth(token),
    )
    assert resp.status_code == 404, resp.text

    resp = client.patch(
        f"/api/v1/contacts/{contact_a}",
        json={"assigned_user_id": user_a},
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text


def test_opportunity_create_rejects_cross_tenant_refs(client):
    db = SessionLocal()
    org_a = h.insert_org(db, "Org A")
    org_b = h.insert_org(db, "Org B")
    user_a = h.insert_user(db, org_a, role="admin")
    foreign_user = h.insert_user(db, org_b, role="asesor")
    pipeline_id, stages = h.insert_pipeline_and_stages(db, org_a)
    db.commit()
    db.close()
    token = create_access_token(subject=user_a, organization_id=org_a, role="admin")

    resp = client.post(
        "/api/v1/opportunities",
        json={"pipeline_id": pipeline_id, "stage_id": stages["open"],
              "name": "Cross-tenant", "assigned_user_id": foreign_user},
        headers=_auth(token),
    )
    assert resp.status_code == 404, resp.text

    resp = client.post(
        "/api/v1/opportunities",
        json={"pipeline_id": pipeline_id, "stage_id": stages["open"],
              "name": "Own-tenant", "assigned_user_id": user_a},
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text


# ── Error hygiene ──────────────────────────────────────────────────────


def test_validation_error_does_not_echo_password(client):
    secret = "S3cret-Sup3r-L0ng-Password!"
    resp = client.post(
        "/api/v1/users/login",
        json={"organization_slug": "abc", "email": "not-an-email",
              "password": secret * 10},  # >128 chars → string_too_long
    )
    assert resp.status_code == 422, resp.text
    assert secret not in resp.text, resp.text


def test_csv_import_rejects_oversized_file(client):
    db = SessionLocal()
    org_id = h.insert_org(db)
    user_id = h.insert_user(db, org_id, role="admin")
    db.commit()
    db.close()
    token = create_access_token(subject=user_id, organization_id=org_id, role="admin")

    # conftest caps MAX_UPLOAD_SIZE_BYTES at 1 MiB.
    resp = client.post(
        "/api/v1/contacts/import",
        files={"file": ("big.csv", b"a" * (1048576 + 1), "text/csv")},
        headers=_auth(token),
    )
    assert resp.status_code == 413, resp.text


def test_jwt_decoder_error_hides_internal_details(client):
    resp = client.get("/api/v1/contacts", headers=_auth("not.a.jwt"))
    assert resp.status_code == 401, resp.text
    assert "reason" not in resp.json().get("error", {}).get("details", {}), resp.text
