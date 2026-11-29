"""Groups made from expenses picked in Activity ("collections"): adding the
picked receipts, re-splitting evenly when someone joins, and letting anyone
on the tab change how an expense is split."""

from fastapi.testclient import TestClient

from app.db.session import get_db
from app.main import app
from app.models import Receipt

API = "/api/v1/splits"


def _client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    return TestClient(app)


def _user(client, email, name):
    token = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Pw12345!", "full_name": name},
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    return headers, client.get("/api/v1/auth/me", headers=headers).json()["id"]


def _receipt(db, user_id, merchant, total):
    receipt = Receipt(
        user_id=user_id,
        merchant=merchant,
        total=total,
        subtotal=total,
        status="extracted",
        currency="USD",
    )
    db.add(receipt)
    db.commit()
    return receipt


def _group(client, headers, name, kind="collection", members=()):
    response = client.post(
        f"{API}/groups",
        headers=headers,
        json={"name": name, "my_name": "Ada", "members": list(members), "kind": kind},
    )
    assert response.status_code == 200
    return response.json()


def _shares(client, headers, group_id):
    summary = client.get(f"{API}/groups/{group_id}/summary", headers=headers).json()
    return {
        s["merchant"]: {x["member"]: x["amount"] for x in s["shares"]}
        for s in summary["splits"]
    }


def test_picked_expenses_go_on_a_new_group(db_session):
    client = _client(db_session)
    try:
        ada, ada_id = _user(client, "ada@example.com", "Ada")
        _, bob_id = _user(client, "bob@example.com", "Bob")
        fuel = _receipt(db_session, ada_id, "Chevron", 52.85)
        park = _receipt(db_session, ada_id, "ParkWhiz", 14.38)
        elsewhere = _receipt(db_session, ada_id, "Safeway", 18.79)
        not_mine = _receipt(db_session, bob_id, "Bob's lunch", 9)

        other = _group(client, ada, "Roommates", kind="group", members=["Cy"])
        client.post(
            f"{API}/groups/{other['id']}/receipts",
            headers=ada,
            json={"receipt_ids": [elsewhere.id]},
        )

        trip = _group(client, ada, "Leavenworth trip")
        assert trip["kind"] == "collection"
        ids = [fuel.id, park.id, elsewhere.id, not_mine.id]
        result = client.post(
            f"{API}/groups/{trip['id']}/receipts",
            headers=ada,
            json={"receipt_ids": ids},
        ).json()
        assert result == {
            "added": 2,
            "already_here": 0,
            "on_another_tab": 1,
            "not_found": 1,
        }
        again = client.post(
            f"{API}/groups/{trip['id']}/receipts",
            headers=ada,
            json={"receipt_ids": [fuel.id]},
        ).json()
        assert again["added"] == 0 and again["already_here"] == 1
        # Only Ada so far: all hers, nothing owed.
        assert _shares(client, ada, trip["id"]) == {"Chevron": {}, "ParkWhiz": {}}
    finally:
        app.dependency_overrides.clear()


def test_joining_a_collection_resplits_its_even_expenses(db_session):
    client = _client(db_session)
    try:
        ada, ada_id = _user(client, "ada@example.com", "Ada")
        bob, _ = _user(client, "bob@example.com", "Bob")
        dinner = _receipt(db_session, ada_id, "Dinner", 30)
        hotel = _receipt(db_session, ada_id, "Hotel", 100)
        trip = _group(client, ada, "Trip")
        client.post(
            f"{API}/groups/{trip['id']}/receipts",
            headers=ada,
            json={"receipt_ids": [dinner.id, hotel.id]},
        )
        # Ada splits the hotel by percent: that choice must survive Bob joining.
        assert (
            client.post(
                f"{API}/groups/{trip['id']}/splits",
                headers=ada,
                json={
                    "receipt_id": hotel.id,
                    "paid_by": "Ada",
                    "mode": "percent",
                    "parts": {"Ada": 100},
                    "replace": True,
                },
            ).status_code
            == 200
        )

        joined = client.post(f"{API}/join/{trip['share_code']}", headers=bob, json={})
        assert joined.status_code == 200
        shares = _shares(client, bob, trip["id"])
        assert shares["Dinner"] == {"Bob": 15}
        assert shares["Hotel"] == {}

        # Adding a person by name counts the same way.
        client.post(
            f"{API}/groups/{trip['id']}/members", headers=ada, json={"name": "Cy"}
        )
        assert _shares(client, ada, trip["id"])["Dinner"] == {"Bob": 10, "Cy": 10}
    finally:
        app.dependency_overrides.clear()


def test_joining_a_regular_tab_leaves_old_splits_alone(db_session):
    client = _client(db_session)
    try:
        ada, ada_id = _user(client, "ada@example.com", "Ada")
        bob, _ = _user(client, "bob@example.com", "Bob")
        dinner = _receipt(db_session, ada_id, "Dinner", 30)
        tab = _group(client, ada, "House", kind="group")
        client.post(
            f"{API}/groups/{tab['id']}/receipts",
            headers=ada,
            json={"receipt_ids": [dinner.id]},
        )
        client.post(f"{API}/join/{tab['share_code']}", headers=bob, json={})
        assert _shares(client, ada, tab["id"])["Dinner"] == {}
    finally:
        app.dependency_overrides.clear()


def test_anyone_on_the_tab_can_change_how_it_is_split(db_session):
    client = _client(db_session)
    try:
        ada, ada_id = _user(client, "ada@example.com", "Ada")
        bob, _ = _user(client, "bob@example.com", "Bob")
        dinner = _receipt(db_session, ada_id, "Dinner", 30)
        off_tab = _receipt(db_session, ada_id, "Private", 5)
        trip = _group(client, ada, "Trip")
        client.post(
            f"{API}/groups/{trip['id']}/receipts",
            headers=ada,
            json={"receipt_ids": [dinner.id]},
        )
        client.post(f"{API}/join/{trip['share_code']}", headers=bob, json={})
        bob_name = next(
            m["name"]
            for m in client.get(
                f"{API}/groups/{trip['id']}/summary", headers=bob
            ).json()["members"]
            if m["name"] != "Ada"
        )

        preview = client.post(
            f"{API}/preview",
            headers=bob,
            json={
                "receipt_id": dinner.id,
                "members": ["Ada", bob_name],
                "paid_by": "Ada",
                "mode": "exact",
                "parts": {"Ada": 20, bob_name: 10},
            },
        )
        assert preview.status_code == 200
        edited = client.post(
            f"{API}/groups/{trip['id']}/splits",
            headers=bob,
            json={
                "receipt_id": dinner.id,
                "paid_by": "Ada",
                "mode": "exact",
                "parts": {"Ada": 20, bob_name: 10},
                "replace": True,
            },
        )
        assert edited.status_code == 200
        assert _shares(client, ada, trip["id"])["Dinner"] == {bob_name: 10}
        # The bill tells Bob's editor it isn't his upload.
        split_id = client.get(f"{API}/groups/{trip['id']}/summary", headers=bob).json()[
            "splits"
        ][0]["split_id"]
        bill = f"{API}/groups/{trip['id']}/splits/{split_id}/receipt"
        assert client.get(bill, headers=bob).json()["mine"] is False
        assert client.get(bill, headers=ada).json()["mine"] is True

        # Not on the tab: Bob can't split it, preview it, or bulk-add it.
        for path, body in (
            (
                f"{API}/groups/{trip['id']}/splits",
                {"receipt_id": off_tab.id, "paid_by": "Ada", "mode": "even"},
            ),
            (
                f"{API}/preview",
                {"receipt_id": off_tab.id, "members": ["Ada"], "paid_by": "Ada"},
            ),
        ):
            assert client.post(path, headers=bob, json=body).status_code == 404
        added = client.post(
            f"{API}/groups/{trip['id']}/receipts",
            headers=bob,
            json={"receipt_ids": [off_tab.id]},
        ).json()
        assert added["added"] == 0 and added["not_found"] == 1
    finally:
        app.dependency_overrides.clear()
