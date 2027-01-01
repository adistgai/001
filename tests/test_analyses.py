"""Testy analiz rozkładów — fake klient S3 na normalized/v1, bez sieci."""

import io
import json

import src.analyses as analyses_module
from src.analyses import analyze_payload, analyze_records, run_analyses

GOOD_ENV = {
    "TIGRIS_ENDPOINT": "https://t3.storage.example.test",
    "TIGRIS_REGION": "auto",
    "TIGRIS_ACCESS_KEY_ID": "test-access-key-id",
    "TIGRIS_SECRET_ACCESS_KEY": "test-secret-access-key",
    "TIGRIS_BUCKET": "mecze-archiwum-test",
}


def rec(**overrides):
    base = {
        "league": "Ekstraklasa",
        "stage": "Main",
        "played": True,
        "ht_home": 1,
        "ht_away": 0,
        "ft_home": 2,
        "ft_away": 0,
        "result_ht": "1",
        "result_ft": "1",
        "btts_ft": False,
        "goals": [
            {"player": "Aaa Adam", "minute_base": 9, "stoppage": None, "side": "home"},
            {"player": "Bbb Bob", "minute_base": 50, "stoppage": None, "side": "home"},
        ],
        "scorers_completeness": "exact",
        "be_odds": {"home": 2.0, "draw": 3.0, "away": 4.0, "books": 1},
        "be_odds_by_book": [{"book": "B1", "home": 2.1, "draw": 3.1, "away": 4.1}],
        "duplicate": False,
        "duplicate_index": 0,
        "duplicate_group_size": 1,
    }
    base.update(overrides)
    return base


class FakeS3Client:
    def __init__(self, objects):
        self.objects = dict(objects)

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def list_objects_v2(self, *, Bucket, Prefix):
        return {"Contents": [{"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)]}


def envelope(*records):
    payload = {"schema_version": 1, "source_key": "mecze/poland.json", "matches": list(records)}
    return json.dumps(payload).encode("utf-8")


def test_analyze_records_basic_and_duplicate_excluded_by_default():
    r1 = rec()
    r2 = rec(
        ht_home=0,
        ht_away=0,
        ft_home=1,
        ft_away=1,
        result_ht="X",
        result_ft="X",
        btts_ft=True,
        goals=[{"player": "Aaa Adam", "minute_base": 10, "stoppage": None, "side": "away"}],
        scorers_completeness="partial",
        be_odds={"home": None, "draw": None, "away": None, "books": 0},
        be_odds_by_book=[],
    )
    r3 = rec(
        played=False,
        ht_home=None,
        ht_away=None,
        ft_home=None,
        ft_away=None,
        result_ht=None,
        result_ft=None,
        goals=[],
        scorers_completeness="unplayed",
        be_odds={"home": None, "draw": None, "away": None, "books": 0},
        be_odds_by_book=[],
    )
    duplicate_copy = rec(duplicate=True, duplicate_index=1, duplicate_group_size=2)

    stats = analyze_records([r1, r2, r3, duplicate_copy])
    assert stats["records_used"] == 3
    assert stats["records_played"] == 2
    assert stats["records_unplayed"] == 1
    assert stats["ft_1_pct"] == 50.0 and stats["ft_x_pct"] == 50.0 and stats["ft_2_pct"] == 0.0
    assert stats["avg_ft_home"] == 1.5 and stats["avg_ft_away"] == 0.5 and stats["avg_total_ft"] == 2.0
    assert stats["total_goals_dist"] == {"0": 0, "1": 0, "2": 2, "3": 0, "4": 0, "5": 0, "6+": 0}
    assert stats["btts_pct"] == 50.0
    assert stats["over15_pct"] == 100.0 and stats["over25_pct"] == 0.0
    assert stats["clean_home_pct"] == 50.0 and stats["clean_away_pct"] == 0.0
    assert stats["htft_matrix"] == {"1->1": 1, "X->X": 1}
    assert stats["scorers_completeness"] == {"exact": 1, "partial": 1, "unplayed": 1}
    exact = stats["scorers_exact"]
    assert exact["matches"] == 1 and exact["goal_entries"] == 2 and exact["distinct_players"] == 2
    odds = stats["odds_be"]
    assert odds["complete_triples"] == 1 and odds["coverage_pct_of_played"] == 50.0
    assert odds["mean_overround_pct"] == 8.33
    assert odds["mean_devig_1_pct"] == 46.2
    assert stats["by_book_matches"] == 1 and stats["by_book_coverage_pct"] == 50.0

    with_duplicates = analyze_records([r1, r2, r3, duplicate_copy], include_duplicates=True)
    assert with_duplicates["records_used"] == 4
    assert with_duplicates["records_played"] == 3
    assert with_duplicates["ft_1_pct"] == 66.7


def test_analyze_payload_groups_by_league():
    payload = {"source_key": "mecze/poland.json", "matches": [rec(), rec(league="I liga", ft_home=0, ft_away=1, result_ft="2")]}
    result = analyze_payload(payload, country_slug="poland")
    assert result["records_in_file"] == 2
    assert result["overall"]["records_played"] == 2
    assert [item["league"] for item in result["leagues"]] == ["Ekstraklasa", "I liga"]
    assert result["leagues"][1]["ft_2_pct"] == 100.0
    # Poziomy z buildera: Ekstraklasa=L1; "I liga" (reguła uniwersalna) też L1.
    assert [item["label"] for item in result["levels"]] == ["L1"]
    assert result["levels"][0]["records_played"] == 2


def test_run_analyses_with_fake_client():
    client = FakeS3Client({"normalized/v1/poland.json": envelope(rec(), rec(duplicate=True, duplicate_index=1))})
    report = run_analyses(client, "bucket", ["poland", "atlantis"])
    assert report["ok"] is False  # atlantis nie istnieje w fake buckecie
    poland = report["countries"][0]
    assert poland["duplicate_marked_records"] == 1
    assert poland["overall"]["records_used"] == 1
    assert any(failure.startswith("atlantis:") for failure in report["failures"])


def test_cli_report_out_writes_same_report(monkeypatch, capsys, tmp_path):
    for key, value in GOOD_ENV.items():
        monkeypatch.setenv(key, value)
    client = FakeS3Client({"normalized/v1/poland.json": envelope(rec())})
    monkeypatch.setattr(analyses_module, "build_s3_client", lambda settings: client)
    report_file = tmp_path / "reports" / "analyses.txt"
    exit_code = analyses_module.main(
        ["--country", "poland", "--no-dotenv", "--report-out", str(report_file)]
    )
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Analizy DAWID" in out
    assert report_file.read_text(encoding="utf-8") == out


def test_cli_missing_config_returns_2(monkeypatch, capsys):
    for key in GOOD_ENV:
        monkeypatch.delenv(key, raising=False)
    assert analyses_module.main(["--country", "poland", "--no-dotenv"]) == 2
    assert "TIGRIS_BUCKET" in capsys.readouterr().err
