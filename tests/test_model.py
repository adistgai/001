"""Testy modelu pilotowego Poisson/Dixon-Coles — syntetyka, bez sieci."""

import io
import json
import math
from datetime import date, timedelta

import pytest

from src.model import (
    FitResult,
    MatchRecord,
    analyze_payload,
    binary_log_loss,
    brier_score,
    devig_probs,
    fit_poisson_dc,
    format_league_list_text,
    format_model_batch_text,
    list_leagues,
    log_loss,
    main,
    parse_league_spec,
    poisson_pmf_list,
    predict_match,
    run_model_batch,
    select_matches,
    simulate_betting,
    walk_forward_predictions,
)

BASE_DATE = date(2020, 1, 1)


def match(day_offset, home, away, home_goals, away_goals, **kwargs):
    return MatchRecord(
        date=(BASE_DATE + timedelta(days=day_offset)).isoformat(),
        home=home,
        away=away,
        home_goals=home_goals,
        away_goals=away_goals,
        league=kwargs.pop("league", "Premier League"),
        odds=kwargs.pop("odds", None),
    )


def record(day_offset=0, home="Arsenal", away="Chelsea", home_goals=2, away_goals=1, **overrides):
    base = {
        "match_date": (BASE_DATE + timedelta(days=day_offset)).isoformat(),
        "home_team": home,
        "away_team": away,
        "league": "Premier League",
        "ft_home": home_goals,
        "ft_away": away_goals,
        "ht_home": 1,
        "ht_away": 0,
        "duplicate": False,
        "match_id": "src:1",
        "be_odds": {"home": 2.0, "draw": 3.4, "away": 3.8, "books": 3},
    }
    base.update(overrides)
    return base


def synthetic_league(days=140):
    """Cztery drużyny; Alpha mocna, Delta słaba — deterministyczny układ wyników."""
    teams = ["Alpha", "Beta", "Gamma", "Delta"]
    matches = []
    for day in range(days):
        home = teams[day % 4]
        away = teams[(day + 1) % 4]
        strength = {"Alpha": 2, "Beta": 1, "Gamma": 0, "Delta": -1}
        home_goals = max(0, 1 + strength[home] - strength[away] + (1 if day % 3 == 0 else 0))
        away_goals = max(0, strength[away] - strength[home] + (1 if day % 4 == 0 else 0))
        matches.append(
            match(
                day,
                home,
                away,
                home_goals,
                away_goals,
                odds=(2.1, 3.3, 3.6),
            )
        )
    return matches


def test_poisson_pmf_list_sums_close_to_one():
    for lam in (0.2, 1.4, 3.0):
        pmf = poisson_pmf_list(lam)
        assert sum(pmf) == pytest.approx(1.0, abs=0.01)
        assert all(p >= 0 for p in pmf)


def test_devig_probs_sum_to_one():
    probs = devig_probs((2.0, 3.0, 4.0))
    assert sum(probs) == pytest.approx(1.0)
    assert probs[0] > probs[1] > probs[2]


def _flat_fit(rho):
    base = math.log(1.4)
    teams = ("Alpha", "Beta")
    zero = {team: 0.0 for team in teams}
    return FitResult(
        base_home=base,
        base_away=base,
        attack_home=dict(zero),
        attack_away=dict(zero),
        defence_home=dict(zero),
        defence_away=dict(zero),
        rho=rho,
        teams=teams,
        train_n=100,
        train_from="2020-01-01",
        train_to="2020-02-01",
        cycles=1,
    )


def test_dixon_coles_negative_rho_raises_draw_probability():
    plain = predict_match(_flat_fit(0.0), "Alpha", "Beta")
    corrected = predict_match(_flat_fit(-0.15), "Alpha", "Beta")
    assert corrected["p_draw"] > plain["p_draw"]
    total = corrected["p_home"] + corrected["p_draw"] + corrected["p_away"]
    assert total == pytest.approx(1.0)


def test_fit_recovers_strong_home_team():
    pattern = [
        ("Alpha", "Beta", 3, 1),
        ("Beta", "Alpha", 1, 2),
        ("Alpha", "Beta", 2, 0),
        ("Beta", "Alpha", 0, 1),
        ("Alpha", "Beta", 1, 1),
        ("Beta", "Alpha", 2, 2),
    ]
    train = [
        match(day, home, away, hg, ag)
        for day in range(60)
        for home, away, hg, ag in [pattern[day % len(pattern)]]
    ]
    fit = fit_poisson_dc(train)
    assert fit.attack_home["Alpha"] > fit.attack_home["Beta"]
    assert fit.attack_away["Alpha"] > fit.attack_away["Beta"]
    assert fit.defence_away["Beta"] > fit.defence_away["Alpha"]
    pred = predict_match(fit, "Alpha", "Beta")
    assert pred["lam_home"] > pred["lam_away"]
    assert pred["p_home"] > pred["p_away"]


def test_fit_keeps_home_and_away_defence_separate():
    # Wall traci 0 goli u siebie, wiele na wyjeździe; Leaky odwrotnie.
    pattern = [
        ("Wall", "Attacker", 2, 0),
        ("Attacker", "Wall", 3, 1),
        ("Leaky", "Attacker", 0, 3),
        ("Attacker", "Leaky", 1, 0),
        ("Wall", "Attacker", 1, 0),
        ("Attacker", "Wall", 2, 1),
        ("Leaky", "Attacker", 1, 2),
        ("Attacker", "Leaky", 0, 0),
    ]
    train = [
        match(day, home, away, hg, ag)
        for day in range(64)
        for home, away, hg, ag in [pattern[day % len(pattern)]]
    ]
    fit = fit_poisson_dc(train)
    assert fit.defence_home["Wall"] < fit.defence_home["Leaky"]
    assert fit.defence_away["Wall"] > fit.defence_away["Leaky"]
    # Attacker strzela mniej na wyjeździe u Walla niż u Leaky'ego...
    assert predict_match(fit, "Wall", "Attacker")["lam_away"] < predict_match(
        fit, "Leaky", "Attacker"
    )["lam_away"]
    # ...a u siebie więcej przeciw Wall (słaba obrona wyjazdowa) niż przeciw Leaky.
    assert predict_match(fit, "Attacker", "Wall")["lam_home"] > predict_match(
        fit, "Attacker", "Leaky"
    )["lam_home"]


def test_fit_on_many_teams_recovers_goal_levels():
    import random

    rng = random.Random(42)
    teams = [f"T{i}" for i in range(20)]
    true_att = {team: rng.uniform(-0.5, 0.5) for team in teams}
    true_def = {team: rng.uniform(-0.5, 0.5) for team in teams}

    def poisson(lam):
        limit = math.exp(-lam)
        k, p = 0, 1.0
        while True:
            p *= rng.random()
            if p <= limit:
                return k
            k += 1

    matches = []
    day = 0
    for _season in range(6):
        for home in teams:
            for away in teams:
                if home == away:
                    continue
                lam_home = math.exp(math.log(1.45) + true_att[home] - true_def[away])
                lam_away = math.exp(math.log(1.15) + true_att[away] - true_def[home])
                matches.append(
                    match(day, home, away, poisson(lam_home), poisson(lam_away))
                )
                day += 1
    fit = fit_poisson_dc(matches)
    assert 1.0 < math.exp(fit.base_home) < 1.9
    assert 0.8 < math.exp(fit.base_away) < 1.7
    pred_home = sum(
        predict_match(fit, m.home, m.away)["lam_home"] for m in matches
    ) / len(matches)
    pred_away = sum(
        predict_match(fit, m.home, m.away)["lam_away"] for m in matches
    ) / len(matches)
    actual_home = sum(m.home_goals for m in matches) / len(matches)
    actual_away = sum(m.away_goals for m in matches) / len(matches)
    assert 0.85 < pred_home / actual_home < 1.15
    assert 0.85 < pred_away / actual_away < 1.15


def test_select_matches_filters_duplicates_unplayed_and_league():
    records = [
        record(0),
        record(1, duplicate=True),
        record(2, ft_home=None, ft_away=None),
        record(3, league="Championship"),
        record(4, be_odds={"home": None, "draw": 3.0, "away": 4.0}),
    ]
    selected = select_matches(records, league="Premier League")
    assert [m.date for m in selected] == ["2020-01-01", "2020-01-05"]
    assert selected[0].odds == (2.0, 3.4, 3.8)
    assert selected[1].odds is None
    with_dupes = select_matches(records, league="Premier League", include_duplicates=True)
    assert len(with_dupes) == 3


def test_walk_forward_waits_for_date_batches():
    # 3 mecze dziennie; min_train=4: po pierwszej dacie train=3 (<4),
    # po drugiej train=6 — ale predykcje drugiej daty nie mogą użyć fitów
    # spoza treningu sprzed daty, więc pierwszy test jest dopiero trzecia data.
    matches = []
    for day in range(6):
        base = day * 3
        matches.append(match(base, "Alpha", "Beta", 2, 0))
        matches.append(match(base, "Beta", "Alpha", 1, 1))
        matches.append(match(base, "Alpha", "Gamma", 1, 0))
    predictions, fit, fits = walk_forward_predictions(matches, min_train=4, refit_every=100)
    assert fit is not None and fits >= 1
    assert predictions[0]["date"] == (BASE_DATE + timedelta(days=6)).isoformat()
    assert all(p["date"] >= predictions[0]["date"] for p in predictions)


def test_log_loss_and_brier_known_values():
    uniform = [(1 / 3, 1 / 3, 1 / 3)]
    assert log_loss(uniform, ["1"]) == pytest.approx(math.log(3), abs=1e-9)
    assert brier_score(uniform, ["1"]) == pytest.approx(
        (1 / 3 - 1) ** 2 + 2 * (1 / 3) ** 2
    )
    assert binary_log_loss([0.5, 0.5], [True, False]) == pytest.approx(math.log(2))


def test_simulate_betting_flat_stake_and_edge_threshold():
    predictions = [
        {
            "outcome": "1",
            "probs": (0.60, 0.25, 0.15),
            "book_probs": (0.45, 0.30, 0.25),
            "odds": (2.2, 3.2, 4.0),
        },
        {
            "outcome": "2",
            "probs": (0.50, 0.30, 0.20),
            "book_probs": (0.48, 0.27, 0.25),
            "odds": (2.0, 3.5, 3.8),
        },
        {
            "outcome": "X",
            "probs": (0.30, 0.45, 0.25),
            "book_probs": (0.28, 0.34, 0.38),
            "odds": (3.0, 3.0, 2.8),
        },
    ]
    result = simulate_betting(predictions, min_edge=0.05)
    # Bets: mecz 1 (edge 0.15 na "1", wygrywa +1.2) i mecz 3 (edge 0.11 na X, wygrywa +2.0).
    assert result["n_bets"] == 2
    assert result["wins"] == 2
    assert result["profit_units"] == pytest.approx(3.2, abs=1e-9)
    assert result["roi_pct"] == pytest.approx(160.0, abs=1e-9)


def test_analyze_payload_smoke_on_synthetic_league():
    matches = synthetic_league()
    records = [
        {
            "match_date": m.date,
            "home_team": m.home,
            "away_team": m.away,
            "league": "Premier League",
            "ft_home": m.home_goals,
            "ft_away": m.away_goals,
            "duplicate": False,
            "match_id": f"src:{i}",
            "be_odds": {"home": 2.1, "draw": 3.3, "away": 3.6},
        }
        for i, m in enumerate(matches)
    ]
    payload = {"source_key": "normalized/v1/england.json", "matches": records}
    report = analyze_payload(
        payload,
        country_slug="england",
        league="Premier League",
        min_train=40,
        refit_every=20,
    )
    assert report["ok"] is True
    assert report["data"]["eligible_matches"] == len(matches)
    assert report["data"]["test_n"] > 0
    assert report["metrics"]["model"]["log_loss"] is not None
    assert report["metrics"]["book_devig"]["n"] == report["data"]["test_n"]
    assert report["latest_fit"] is not None
    assert -0.25 <= report["latest_fit"]["rho"] <= 0.25
    calibration = report["calibration_deciles"]["1x2_1"]
    assert sum(row["n"] for row in calibration) == report["data"]["test_n"]
    assert report["period_breakdown"]


def test_analyze_payload_insufficient_data_is_not_ok():
    payload = {"matches": [record(0), record(1)]}
    report = analyze_payload(
        payload, country_slug="england", league="Premier League", min_train=1000
    )
    assert report["ok"] is False
    assert report["data"]["test_n"] == 0
    assert report["failures"]


def records_from_matches(matches):
    return [
        {
            "match_date": m.date,
            "home_team": m.home,
            "away_team": m.away,
            "league": m.league or "Premier League",
            "ft_home": m.home_goals,
            "ft_away": m.away_goals,
            "duplicate": False,
            "match_id": f"src:{i}",
            "be_odds": (
                {"home": m.odds[0], "draw": m.odds[1], "away": m.odds[2]}
                if m.odds
                else {"home": None, "draw": None, "away": None}
            ),
        }
        for i, m in enumerate(matches)
    ]


class FakeS3Client:
    def __init__(self, objects):
        self.objects = dict(objects)
        self.get_counts = {}

    def get_object(self, *, Bucket, Key):
        self.get_counts[Key] = self.get_counts.get(Key, 0) + 1
        return {"Body": io.BytesIO(self.objects[Key])}

    def list_objects_v2(self, *, Bucket, Prefix):
        return {
            "Contents": [
                {"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)
            ]
        }


def envelope_bytes(records):
    return json.dumps({"source_key": "normalized/v1/x.json", "matches": records}).encode()


def test_parse_league_spec():
    assert parse_league_spec(" England : Premier League ") == ("england", "Premier League")
    assert parse_league_spec("poland:Ekstraklasa") == ("poland", "Ekstraklasa")
    for bad in ("england", ":Premier League", "england:", "eng land:Premier League"):
        with pytest.raises(ValueError):
            parse_league_spec(bad)


def test_list_leagues_catalog_with_specs():
    records = [
        record(0),
        record(1),
        record(2, ft_home=None, ft_away=None),
        record(3, league="Championship"),
        record(4, league="Championship"),
        record(5, duplicate=True),
    ]
    client = FakeS3Client({"normalized/v1/england.json": envelope_bytes(records)})
    catalog = list_leagues(client, "bucket", country_slug="england")
    assert catalog["ok"] is True
    rows = {row["league"]: row for row in catalog["countries"][0]["leagues"]}
    assert rows["Premier League"]["eligible_matches"] == 2
    assert rows["Premier League"]["with_odds"] == 2
    assert rows["Premier League"]["spec"] == "england:Premier League"
    assert rows["Premier League"]["level"] == "L1"
    assert rows["Championship"]["eligible_matches"] == 2
    assert rows["Championship"]["level"] == "L2"
    text = format_league_list_text(catalog)
    assert "england:Premier League" in text
    assert "england:Championship" in text


def test_run_model_batch_continues_after_failures_and_caches_country():
    england_records = records_from_matches(synthetic_league())
    england_records += [record(200 + i, league="Championship") for i in range(5)]
    client = FakeS3Client({"normalized/v1/england.json": envelope_bytes(england_records)})
    batch = run_model_batch(
        client,
        "bucket",
        ["england:Premier League", "england:Championship", "poland:Ekstraklasa"],
        min_train=40,
        refit_every=20,
    )
    assert batch["ok"] is False
    assert [r["league"] for r in batch["reports"]] == ["Premier League", "Championship"]
    assert batch["reports"][0]["ok"] is True
    assert batch["reports"][0]["data"]["test_n"] > 0
    assert batch["reports"][1]["ok"] is False
    assert any(f.startswith("poland:Ekstraklasa:") for f in batch["failures"])
    assert any(f.startswith("england:Championship:") for f in batch["failures"])
    # Payload Anglii pobrany raz mimo dwóch lig z tego kraju.
    assert client.get_counts["normalized/v1/england.json"] == 1
    text = format_model_batch_text(batch)
    assert "england:Premier League" in text
    assert "poland:Ekstraklasa" in text


def test_cli_selection_modes_validation():
    with pytest.raises(SystemExit):
        main([])
    with pytest.raises(SystemExit):
        main(["--country", "england"])
    with pytest.raises(SystemExit):
        main(["--list-leagues", "--league-spec", "england:Premier League"])
    with pytest.raises(SystemExit):
        main(["--league-spec", "england"])
