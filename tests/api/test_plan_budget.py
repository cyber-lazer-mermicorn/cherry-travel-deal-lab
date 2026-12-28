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


def test_negative_budget_is_not_treated_as_no_limit():
    response = client.post("/api/plan", json={"destination": "LAX", "budget": -1})
    assert response.status_code == 422


def test_lowest_cost_option_is_visible_alongside_top_ranked_offers(monkeypatch):
    from main import planner
    from src.scorer import Deal
    def inventory(kind):
        # Paying slightly more gets a much larger rack discount and a higher score.
        return [Deal(source=str(i), title=kind, price=price, original_price=rack, kind=kind)
                for i, (price, rack) in enumerate([(100, 100), (110, 1000), (120, 1000)])]
    monkeypatch.setattr(planner.searcher, "search_flights", lambda *args: inventory("flight"))
    monkeypatch.setattr(planner.searcher, "search_hotels", lambda *args: inventory("hotel"))
    response = client.post("/api/plan", json={"destination": "LAX", "nights": 1})
    assert response.status_code == 200
    data = response.json()
    assert len(data["packages"]) == 6
    assert data["money"]["best_all_in"] == 235
    assert any(p["all_in_estimate"] == 235 for p in data["packages"])


def test_lowest_all_in_uses_entire_available_inventory(monkeypatch):
    """A cheaper fourth option should not disappear before package scoring."""
    from main import planner
    from src.scorer import Deal

    def inventory(kind, low):
        return [Deal(id=f"{kind}-{i}", source=str(i), title=kind, price=price,
                     original_price=price, kind=kind)
                for i, price in enumerate((120, 110, 100, low))]
    monkeypatch.setattr(planner.searcher, "search_flights", lambda *args: inventory("flight", 25))
    monkeypatch.setattr(planner.searcher, "search_hotels", lambda *args: inventory("hotel", 30))
    r = client.post("/api/plan", json={"destination": "LAX", "budget": 100, "nights": 1})
    assert r.status_code == 200
    plan = r.json()
    assert plan["money"]["best_all_in"] == 90
    assert plan["money"]["headroom"] == 10
    assert any(p["flight"]["id"] == "flight-3" and p["hotel"]["id"] == "hotel-3"
               and p["fits_budget"] for p in plan["packages"])


def test_budget_is_a_comparison_not_a_price_source(monkeypatch):
    low = request_plan(monkeypatch, 100)
    high = request_plan(monkeypatch, 2000)
    assert low["money"]["best_all_in"] == high["money"]["best_all_in"] == 1230
    assert low["money"]["headroom"] == -1130
    assert high["money"]["headroom"] == 770


def test_search_rejects_negative_budget():
    r = client.post("/api/search", json={"destination": "LAX", "budget": -1})
    assert r.status_code == 422


def test_planner_reports_prices_as_illustrative(monkeypatch):
    plan = request_plan(monkeypatch, 2000)
    assert plan["inventory_source"] == "sample"
    assert "sample" in plan["money"]["tip"].lower()
    assert "book" not in plan["money"]["tip"].lower()
