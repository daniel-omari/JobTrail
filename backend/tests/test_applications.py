"""Adding and editing applications by hand."""
from datetime import date, timedelta

import pytest

from jobtrail import repo
from jobtrail.models import Extraction


def add(client, **fields):
    return client.post("/api/applications", json={"company": "Acme", "role": "Dev"} | fields)


@pytest.mark.parametrize("field", ["company", "role"])
def test_blank_names_are_refused(client, field):
    assert add(client, **{field: "   "}).status_code == 422
    app_id = add(client).json()["id"]
    assert client.patch(f"/api/applications/{app_id}", json={field: "   "}).status_code == 422


def test_names_are_trimmed(client):
    assert add(client, company="  Acme  ").json()["company"] == "Acme"


def test_a_future_date_is_refused(client):
    assert add(client, date=str(date.today() + timedelta(days=1))).status_code == 422
    assert add(client, date=str(date.today())).status_code == 200


def test_adding_it_again_keeps_the_old_notes(client):
    add(client, notes="Ask about hybrid")
    assert add(client, notes="Interview Thu 2pm").json()["notes"] == "Ask about hybrid\nInterview Thu 2pm"
    assert add(client, notes="Interview Thu 2pm").json()["notes"] == "Ask about hybrid\nInterview Thu 2pm"
    assert add(client, notes="x" * 990).status_code == 422
    assert len(client.get("/api/applications").json()[0]["history"]) == 3      # the refused one left nothing behind


def test_a_stage_change_takes_effect_even_after_a_later_dated_event(client, conn):
    ex = Extraction(company="Acme", role="Dev", status="Applied")
    app_id = repo.record_event(conn, ex, date.today() + timedelta(days=3), "manual", "", None)
    conn.commit()
    assert client.patch(f"/api/applications/{app_id}", json={"status": "Interview"}).json()["current_status"] == "Interview"
