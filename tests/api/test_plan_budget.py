"""Exercise the deployed ASGI entry point with repeatable fares and no external calls."""
from fastapi.testclient import TestClient
import pytest

from api.index import app
from src import searcher

client = TestClient(app)


def request_plan(monkeypatch, budget, *, nights=2, travelers=2):
    # Keep the real inventory generator, scorer and routing. Control only its jitter.
    monkeypatch.setattr(searcher.random, "uniform", lambda low, high: 1.0)
    response = client.post("/api/plan", json={
        "destination": "LAX", "budget": budget, "nights": nights, "travelers": travelers,
    })
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(("budget", "headroom", "fits", "grade"), [
    (1200, -30, False, "tight"), (1230, 0, True, "fits"), (1600, 370, True, "under"),
])
def test_budget_includes_food_and_transit(monkeypatch, budget, headroom, fits, grade):
    plan = request_plan(monkeypatch, budget)
    money = plan["money"]
    assert money["best_total"] == 1090  # two $450 tickets plus one two-night $95 room
    assert money["best_all_in"] == 1230  # $35 x two travelers x two nights
    assert money["headroom"] == headroom
    assert plan["packages"]
    for package in plan["packages"]:
        assert package["total"] == 1090
        assert package["fits_budget"] is fits
        assert package["score"]["budget_fit"] == grade
    if not fits:
        assert "over budget" in money["tip"].lower()


def test_no_budget_keeps_headroom_unknown(monkeypatch):
    plan = request_plan(monkeypatch, 0)
    assert plan["money"]["headroom"] is None
    assert all(p["score"]["budget_fit"] == "no_budget" for p in plan["packages"])


def test_single_traveler_one_night(monkeypatch):
    plan = request_plan(monkeypatch, 1000, nights=1, travelers=1)
    assert plan["money"]["best_total"] == 545
    assert plan["money"]["best_all_in"] == 580
    assert plan["money"]["headroom"] == 420
