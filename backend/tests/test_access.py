"""Access matrix: firm isolation + client-level access control."""

def cid(ids, name):
    return ids["clients"][name]


def test_assigned_accountant_can_open_client(make_client, ids):
    alice = make_client("alice@northwind.test")
    assert alice.get(f"/api/clients/{cid(ids, 'Juniper Transit')}").status_code == 200
    assert alice.get(f"/api/clients/{cid(ids, 'Meridian Venue Works')}").status_code == 200


def test_unassigned_member_of_same_firm_denied(make_client, ids):
    bob = make_client("bob@northwind.test")
    for name in ("Juniper Transit", "Meridian Venue Works"):
        assert bob.get(f"/api/clients/{cid(ids, name)}").status_code == 404
    firm_a = ids["firms"]["A"]
    assert bob.get(f"/api/firms/{firm_a}/clients").json() == []


def test_member_of_other_firm_denied(make_client, ids):
    dave = make_client("dave@harbor.test")
    assert dave.get(f"/api/clients/{cid(ids, 'Juniper Transit')}").status_code == 404
    # cannot even list another firm's clients
    assert dave.get(f"/api/firms/{ids['firms']['A']}/clients").status_code == 404
    assert dave.get(f"/api/clients/{cid(ids, 'Cedar Fulfilment')}").status_code == 200


def test_client_user_sees_only_own_workspace(make_client, ids):
    carol = make_client("carol@juniper.test")
    assert carol.get(f"/api/clients/{cid(ids, 'Juniper Transit')}").status_code == 200
    assert carol.get(f"/api/clients/{cid(ids, 'Meridian Venue Works')}").status_code == 404


def test_admin_sees_all_clients_in_own_firm_only(make_client, ids):
    admin = make_client("admin@northwind.test")
    names = {c["name"] for c in admin.get(f"/api/firms/{ids['firms']['A']}/clients").json()}
    assert names == {"Juniper Transit", "Meridian Venue Works"}
    assert admin.get(f"/api/clients/{cid(ids, 'Cedar Fulfilment')}").status_code == 404


def test_unauthenticated_is_401(make_client, ids):
    anon = make_client()
    assert anon.get(f"/api/clients/{cid(ids, 'Juniper Transit')}").status_code == 401


def test_unknown_client_looks_same_as_forbidden(make_client, ids):
    bob = make_client("bob@northwind.test")
    assert bob.get("/api/clients/does-not-exist").status_code == 404


def test_only_admin_can_create_clients_and_assign(make_client, ids):
    firm_a = ids["firms"]["A"]
    alice = make_client("alice@northwind.test")
    assert alice.post(f"/api/firms/{firm_a}/clients", json={"name": "X"}).status_code == 403
    admin = make_client("admin@northwind.test")
    r = admin.post(f"/api/firms/{firm_a}/clients", json={"name": "New Client"})
    assert r.status_code == 201
    new_id = r.json()["id"]
    # bob gains access only after being assigned
    bob = make_client("bob@northwind.test")
    assert bob.get(f"/api/clients/{new_id}").status_code == 404
    admin.post(f"/api/clients/{new_id}/assignments", json={"user_id": ids["users"]["bob@northwind.test"]})
    assert bob.get(f"/api/clients/{new_id}").status_code == 200
    admin.delete(f"/api/clients/{new_id}/assignments/{ids['users']['bob@northwind.test']}")
    assert bob.get(f"/api/clients/{new_id}").status_code == 404


def test_cannot_assign_user_from_another_firm(make_client, ids):
    admin = make_client("admin@northwind.test")
    r = admin.post(
        f"/api/clients/{cid(ids, 'Juniper Transit')}/assignments",
        json={"user_id": ids["users"]["dave@harbor.test"]},
    )
    assert r.status_code == 422
