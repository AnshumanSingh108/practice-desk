"""Demo seed: two independent firms, three clients. Synthetic users only.

Firm A (Northwind Associates): owner, admin, alice (Juniper+Meridian),
  bob (UNASSIGNED to every client), carol (client_user, Juniper only)
  clients: Juniper Transit, Meridian Venue Works
Firm B (Harbor & Co): owner, dave (accountant); client: Cedar Fulfilment
Idempotent: safe to run repeatedly.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import hash_password
from app.db.models import Client, ClientAssignment, Firm, FirmMember, User

DEMO_PASSWORD = "DemoPass123!"  # demo accounts only; synthetic data

FIRMS = {
    "A": {
        "name": "Northwind Associates",
        "members": [
            ("owner@northwind.test", "owner"), ("admin@northwind.test", "admin"),
            ("alice@northwind.test", "accountant"), ("bob@northwind.test", "accountant"),
            ("carol@juniper.test", "client_user"),
        ],
        "clients": ["Juniper Transit", "Meridian Venue Works"],
        "assign": {
            "Juniper Transit": ["alice@northwind.test", "carol@juniper.test"],
            "Meridian Venue Works": ["alice@northwind.test"],
        },
    },
    "B": {
        "name": "Harbor & Co",
        "members": [("owner@harbor.test", "owner"), ("dave@harbor.test", "accountant")],
        "clients": ["Cedar Fulfilment"],
        "assign": {"Cedar Fulfilment": ["dave@harbor.test"]},
    },
}


def seed(db: Session) -> dict:
    out = {"users": {}, "firms": {}, "clients": {}}
    pw = hash_password(DEMO_PASSWORD)
    for key, spec in FIRMS.items():
        firm = db.scalar(select(Firm).where(Firm.name == spec["name"]))
        if firm is None:
            firm = Firm(name=spec["name"])
            db.add(firm)
            db.flush()
        out["firms"][key] = firm.id
        for email, role in spec["members"]:
            u = db.scalar(select(User).where(User.email == email))
            if u is None:
                u = User(email=email, password_hash=pw)
                db.add(u)
                db.flush()
            out["users"][email] = u.id
            if db.get(FirmMember, (firm.id, u.id)) is None:
                db.add(FirmMember(firm_id=firm.id, user_id=u.id, role=role))
        for name in spec["clients"]:
            c = db.scalar(select(Client).where(Client.firm_id == firm.id, Client.name == name))
            if c is None:
                c = Client(firm_id=firm.id, name=name)
                db.add(c)
                db.flush()
            out["clients"][name] = c.id
            for email in spec["assign"].get(name, []):
                if db.get(ClientAssignment, (c.id, out["users"][email])) is None:
                    db.add(ClientAssignment(client_id=c.id, user_id=out["users"][email]))
    db.commit()
    return out
