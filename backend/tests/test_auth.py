def test_signup_creates_own_firm_and_no_access_to_others(make_client, ids):
    c = make_client()
    r = c.post("/api/auth/signup", json={
        "email": "solo@example.com", "password": "longenough1", "firm_name": "Solo Practice"})
    assert r.status_code == 201
    firms = r.json()["firms"]
    assert len(firms) == 1 and firms[0]["role"] == "owner"
    assert firms[0]["firm_id"] not in ids["firms"].values()
    # no access to seeded firms/clients
    assert c.get(f"/api/firms/{ids['firms']['A']}/clients").status_code == 404
    assert c.get(f"/api/clients/{ids['clients']['Juniper Transit']}").status_code == 404
    # but can use own firm
    own = firms[0]["firm_id"]
    assert c.post(f"/api/firms/{own}/clients", json={"name": "First Client"}).status_code == 201


def test_duplicate_email_rejected(make_client):
    c = make_client()
    body = {"email": "alice@northwind.test", "password": "longenough1", "firm_name": "Evil"}
    assert c.post("/api/auth/signup", json=body).status_code == 409


def test_login_wrong_password(make_client):
    c = make_client()
    r = c.post("/api/auth/login", json={"email": "alice@northwind.test", "password": "nope"})
    assert r.status_code == 401


def test_me_and_logout(make_client):
    c = make_client("alice@northwind.test")
    assert c.get("/api/auth/me").json()["email"] == "alice@northwind.test"
    c.post("/api/auth/logout")
    assert c.get("/api/auth/me").status_code == 401


def test_bearer_token_works(make_client):
    c = make_client()
    tok = c.post("/api/auth/login", json={"email": "alice@northwind.test", "password": "DemoPass123!"}).json()["token"]
    c2 = make_client()
    assert c2.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
