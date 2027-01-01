import math

import pytest

from src.odds_engine import (
    clv,
    clv_1x2,
    consensus_odds,
    devig,
    ev,
    margin,
    summarize_market,
)
from src.backtest_engine import Bet, backtest, bets_from_predictions, decision_gate


def test_devig_methods_sum_to_one_and_keep_order():
    odds = [2.0, 3.5, 4.0]
    for method in ("proportional", "additive", "shin"):
        probs = devig(odds, method)
        assert math.isclose(sum(probs), 1.0, abs_tol=1e-9)
        assert probs[0] > probs[1] > probs[2]


def test_margin_positive_for_bookmaker_prices():
    assert margin([2.0, 3.5, 4.0]) > 0


def test_ev_and_invalid_odds():
    assert ev(0.5, 2.2) == pytest.approx(0.1)
    with pytest.raises(ValueError):
        ev(0.5, 1.0)


def test_clv_none_without_closing_line():
    assert clv(2.0, None) is None
    assert clv_1x2([2.0, 3.5, 4.0], None, 0) is None


def test_clv_positive_when_entered_price_beats_close():
    assert clv_1x2([2.5, 3.4, 3.0], [2.0, 3.5, 4.0], 0) > 0


def test_consensus_uses_closing_snapshots_only_when_asked():
    rows = [
        {"book": "a", "home_odds": 2.0, "draw_odds": 3.5, "away_odds": 4.0, "is_closing": False},
        {"book": "b", "home_odds": 2.2, "draw_odds": 3.4, "away_odds": 3.6, "is_closing": True},
    ]
    assert consensus_odds(rows, prefer_closing=True) == (2.2, 3.4, 3.6)
    assert consensus_odds([]) is None
    summary = summarize_market(rows)
    assert summary["closing_available"] is True
    assert summary["clv"] is not None


def test_bets_respect_edge_and_prediction_before_kickoff():
    rows = [
        {
            "country": "x", "match_id": "1", "date": "2024-01-01",
            "odds_home": 2.0, "odds_draw": 3.5, "odds_away": 4.0,
            "p_home": 0.7, "p_draw": 0.2, "p_away": 0.1,
            "result_1x2": "1", "prediction_at": "2023-12-31T10:00", "kickoff": "2024-01-01T15:00",
        },
        {  # predykcja po kickoffie — odrzucona
            "country": "x", "match_id": "2", "date": "2024-01-01",
            "odds_home": 2.0, "odds_draw": 3.5, "odds_away": 4.0,
            "p_home": 0.7, "p_draw": 0.2, "p_away": 0.1,
            "result_1x2": "1", "prediction_at": "2024-01-01T16:00", "kickoff": "2024-01-01T15:00",
        },
    ]
    bets = bets_from_predictions(rows, edge_threshold=0.05)
    assert {b.match_id for b in bets} == {"1"}
    assert all(b.outcome in (0, 1) for b in bets)


def test_backtest_flat_roi_and_gate_needs_sample():
    bets = [
        Bet("2024-01-01", "x", str(i), "1x2_home", "1", 2.0, 0.6, 0.5, 1 if i % 2 else 0)
        for i in range(10)
    ]
    report = backtest(bets, bootstrap=50)
    assert report["flat"]["n"] == 10
    assert report["flat"]["roi"] == pytest.approx(0.0)
    assert report["gate"]["gate"] == "INCUBATE"
    assert report["sample_warning"] is True


def test_decision_gate_ship_and_kill():
    assert decision_gate(500, (0.01, 0.1), 0.02)["gate"] == "SHIP"
    assert decision_gate(500, (-0.2, -0.05), None)["gate"] == "KILL"
