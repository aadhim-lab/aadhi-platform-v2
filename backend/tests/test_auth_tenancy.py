from tests.conftest import login, register


def test_health(client):
    assert client.get("/api/v1/healthz").json()["status"] == "ok"
    assert client.get("/api/v1/readyz").status_code == 200


def test_login_and_me(client):
    login(client)
    me = client.get("/api/v1/auth/me").json()
    assert me["role"] == "platform_owner"
    assert "password_hash" not in me and "mfa_secret_enc" not in me


def test_unauthenticated_rejected(client):
    assert client.get("/api/v1/projects").status_code == 401


def test_wrong_password_and_lockout(client):
    register(client, "Lock Org", "lock@example.com")
    client.cookies.clear()
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"email": "lock@example.com", "password": "nope"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"email": "lock@example.com", "password": "TenantPassw0rd!1"})
    assert r.status_code == 423


def test_tenant_isolation(client):
    register(client, "Tenant A", "a@example.com")
    pid = client.post("/api/v1/projects", json={"name": "A secret project", "requirement": "x"}).json()["id"]
    client.cookies.clear()
    register(client, "Tenant B", "b@example.com")
    assert client.get(f"/api/v1/projects/{pid}").status_code == 404
    assert client.post(f"/api/v1/projects/{pid}/analyse").status_code == 404
    assert all(p["id"] != pid for p in client.get("/api/v1/projects").json())
    assert client.get(f"/api/v1/projects/{pid}/artifacts").status_code == 404


def test_rbac_read_only_cannot_create(client):
    register(client, "RBAC Org", "rbac-owner@example.com")
    r = client.post("/api/v1/admin/users", json={"email": "viewer@example.com", "name": "V", "role": "read_only"})
    assert r.status_code == 201
    pw = r.json()["temporary_password"]
    assert client.post("/api/v1/admin/users", json={"email": "x@example.com", "name": "X", "role": "platform_owner"}).status_code == 403
    client.cookies.clear()
    login(client, "viewer@example.com", pw)
    assert client.post("/api/v1/projects", json={"name": "Nope", "requirement": "x"}).status_code == 403
    assert client.get("/api/v1/admin/users").status_code == 403
    assert client.get("/api/v1/projects").status_code == 200


def test_idempotent_create(client):
    register(client, "Idem Org", "idem@example.com")
    h = {"Idempotency-Key": "same-key"}
    a = client.post("/api/v1/projects", json={"name": "P1", "requirement": "x"}, headers=h).json()
    b = client.post("/api/v1/projects", json={"name": "P1", "requirement": "x"}, headers=h).json()
    assert a["id"] == b["id"]


def test_mfa_flow(client):
    import pyotp

    register(client, "MFA Org", "mfa@example.com")
    secret = client.post("/api/v1/auth/mfa/setup").json()["secret"]
    assert client.post("/api/v1/auth/mfa/enable", json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    client.cookies.clear()
    r = client.post("/api/v1/auth/login", json={"email": "mfa@example.com", "password": "TenantPassw0rd!1"})
    assert r.status_code == 401 and r.json()["detail"] == "mfa_required"
    r = client.post("/api/v1/auth/login", json={"email": "mfa@example.com", "password": "TenantPassw0rd!1",
                                                "otp": pyotp.TOTP(secret).now()})
    assert r.status_code == 200
