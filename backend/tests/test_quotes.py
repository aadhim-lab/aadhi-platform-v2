"""Request a quote: customers see no prices, can ask for a quote, and the platform team answers it."""
import uuid

from fastapi.testclient import TestClient

from tests.conftest import login, register


def _tenant(client, name="Quote Co"):
    email = f"q-{uuid.uuid4().hex[:8]}@example.com"
    user = register(client, f"{name} {uuid.uuid4().hex[:4]}", email)
    return user, email


def test_customers_do_not_see_prices_but_platform_staff_do(client):
    owner = login(client)
    assert owner["show_prices"] is True
    c2 = TestClient(client.app)
    user, _ = _tenant(c2)
    assert user["show_prices"] is False
    assert c2.get("/api/v1/auth/me").json()["show_prices"] is False


def test_request_reply_and_scoping(client, monkeypatch):
    sent = []
    monkeypatch.setattr("app.routers.quotes.send_mail", lambda to, subject, text, html=None: sent.append((to, subject)))
    a = TestClient(client.app)
    _tenant(a, "Alpha")
    pid = a.post("/api/v1/projects", json={"name": "Portal", "requirement": "A customer portal"}).json()["id"]

    r = a.post("/api/v1/quotes", json={"project_id": pid, "message": "Need this by March"})
    assert r.status_code == 201, r.text
    q = r.json()
    assert q["status"] == "open" and q["project_name"] == "Portal"
    assert any(to == "owner@example.com" for to, _ in sent)  # the platform team is emailed
    assert a.post("/api/v1/quotes", json={"project_id": pid}).status_code == 409  # one open request at a time

    b = TestClient(client.app)
    _tenant(b, "Beta")
    assert b.get("/api/v1/quotes").json() == []  # another organisation sees nothing
    assert b.post("/api/v1/quotes", json={"project_id": pid}).status_code == 404  # nor can use its project
    assert a.patch(f"/api/v1/quotes/{q['id']}", json={"reply": "x"}).status_code == 403  # customers cannot answer

    login(client)
    assert any(x["id"] == q["id"] for x in client.get("/api/v1/quotes").json())
    sent.clear()
    r = client.patch(f"/api/v1/quotes/{q['id']}", json={"status": "quoted", "reply": "Fixed price, 6 weeks."})
    assert r.status_code == 200 and r.json()["status"] == "quoted"
    assert sent and sent[0][0].startswith("q-")  # the customer is emailed the reply
    mine = a.get("/api/v1/quotes").json()
    assert mine[0]["reply"] == "Fixed price, 6 weeks."


def test_website_quote_without_an_account(client, monkeypatch):
    sent = []
    monkeypatch.setattr("app.routers.quotes.send_mail", lambda to, subject, text, html=None: sent.append((to, subject)))
    v = TestClient(client.app)
    body = {"name": "Priya", "email": f"p-{uuid.uuid4().hex[:6]}@example.org", "company": "Acme Health",
            "plan": "scale", "message": "Two apps, 40 users"}
    assert v.post("/api/v1/public/quotes", json=body).status_code == 201
    assert any(to == "admin@intelliaadhi.io" for to, _ in sent)  # the platform mailbox gets it
    assert v.post("/api/v1/public/quotes", json={**body, "email": "not-an-email"}).status_code == 422
    sent.clear()
    assert v.post("/api/v1/public/quotes", json={**body, "website": "http://spam"}).status_code == 201
    assert not sent  # the honeypot is silently dropped
    v.post("/api/v1/public/quotes", json=body)
    v.post("/api/v1/public/quotes", json=body)
    assert v.post("/api/v1/public/quotes", json=body).status_code == 429  # 3 an hour per address or network

    login(client)
    q = next(x for x in client.get("/api/v1/quotes").json() if x["contact_email"] == body["email"])
    assert q["source"] == "website" and q["organisation"] == "Acme Health" and q["plan_name"] == "Scale"
    assert "ip_hash" not in q
