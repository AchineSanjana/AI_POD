"""Exercise signup and login against a real transactional account database."""

from fastapi.testclient import TestClient

from src.api.app import app
from src.api.rate_limiter import SIGNUP_RATE_LIMITER


def test_sqlite_signup_login_and_unique_email(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCOUNT_DATABASE_URL", f"sqlite:///{tmp_path / 'accounts.db'}")
    monkeypatch.setenv("MONETIZATION_KEY_GATING", "true")
    SIGNUP_RATE_LIMITER.reset()
    client = TestClient(app)
    payload = {
        "company_name": "Database Company",
        "email": "Owner@Database.example",
        "password": "LongAndUniquePassword123!",
    }
    signup = client.post("/v1/accounts/signup", json=payload)
    assert signup.status_code == 201, signup.text
    assert signup.json()["private_key"] is None
    assert (tmp_path / "accounts.db").exists()

    duplicate = client.post("/v1/accounts/signup", json={**payload, "email": payload["email"].lower()})
    assert duplicate.status_code == 409
    assert client.post("/v1/accounts/login", json={**payload, "password": "wrong"}).status_code == 401

    login = client.post("/v1/accounts/login", json={**payload, "email": payload["email"].lower()})
    assert login.status_code == 200, login.text
    me = client.get("/v1/accounts/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"})
    assert me.status_code == 200
    assert me.json()["tenant_id"] == signup.json()["tenant_id"]
    assert "password" not in me.text
    SIGNUP_RATE_LIMITER.reset()
