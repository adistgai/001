"""Testy inwentaryzacji i sondy schematu — fake klient S3, bez sieci."""

import io
import json
from datetime import UTC, datetime

from src import inventory
from src.tigris_client import list_object_infos

GOOD_ENV = {
    "TIGRIS_ENDPOINT": "https://t3.storage.example.test",
    "TIGRIS_REGION": "auto",
    "TIGRIS_ACCESS_KEY_ID": "test-access-key-id",
    "TIGRIS_SECRET_ACCESS_KEY": "test-secret-access-key",
    "TIGRIS_BUCKET": "mecze-archiwum-test",
}


class FakePaginator:
    def __init__(self, objects):
        self._objects = objects

    def paginate(self, *, Bucket, Prefix=""):
        yield {
            "Contents": [
                obj for obj in self._objects if obj["Key"].startswith(Prefix)
            ]
        }


class FakeS3Client:
    def __init__(self, objects=None, payloads=None):
        self._objects = objects or {}
        self._payloads = payloads or {}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return FakePaginator(
            [
                {"Key": key, "Size": size, "LastModified": modified}
                for key, (size, modified) in self._objects.items()
            ]
        )

    def head_object(self, *, Bucket, Key):
        size, modified = self._objects[Key]
        return {"ContentLength": size, "LastModified": modified, "ContentType": "application/json"}

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(json.dumps(self._payloads[Key]).encode("utf-8"))}


POLAND_PAYLOAD = {
    "generated_at": "2026-12-31T10:00:00Z",
    "demo": False,
    "count": 3,
    "matches": [
        {
            "date": "2026-07-18",
            "league": "Ekstraklasa",
            "season": 2026,
            "home": {"name": "Lech", "id": 1},
            "away": {"name": "Legia", "id": 2},
            "odds": {"1": 2.1, "x": 3.2, "2": 3.4},
            "played": True,
        },
        {
            "date": "2026-07-19",
            "league": "Ekstraklasa",
            "season": 2026,
            "home": {"name": "Wisła", "id": 3},
            "away": {"name": "Cracovia", "id": 4},
            "odds": {"1": 1.9, "x": 3.3, "2": 3.8},
            "played": True,
        },
        {
            "date": "2026-07-25",
            "league": "I liga",
            "season": 2026,
            "home": {"name": "Ruch", "id": 5},
            "away": None,
            "odds": None,
            "played": False,
        },
    ],
}


def make_client() -> FakeS3Client:
    stamp = datetime(2027, 1, 1, 16, 2, tzinfo=UTC)
    return FakeS3Client(
        objects={
            "mecze/poland.json": (29_910_000, stamp),
            "mecze/england.json": (18_000_000, stamp),
            "mecze/manifest.json": (4_000, stamp),
            "index.json": (8_000, stamp),
            "notes/readme.txt": (120, stamp),
        },
        payloads={"mecze/poland.json": POLAND_PAYLOAD},
    )


# --- list_object_infos / inventory ------------------------------------------


def test_list_object_infos_normalizes_metadata():
    infos = list_object_infos(make_client(), "b", "mecze/")
    assert [i["key"] for i in infos] == ["mecze/poland.json", "mecze/england.json", "mecze/manifest.json"]
    assert infos[0]["size"] == 29_910_000
    assert infos[0]["last_modified"] == "2027-01-01T16:02:00Z"


def test_inventory_report_groups_and_countries():
    objects = list_object_infos(make_client(), "b", "")
    report = inventory.inventory_report(objects, bucket="b", prefix="")
    assert report["total_objects"] == 5
    assert report["by_top_prefix"]["mecze"] == {"count": 3, "size": 29_910_000 + 18_000_000 + 4_000}
    assert report["by_top_prefix"]["(root)"]["count"] == 1
    assert report["by_extension"][".json"]["count"] == 4
    assert report["by_extension"][".txt"]["count"] == 1
    assert report["country_slugs"] == ["england", "poland"]
    assert "notes/readme.txt" in report["other_keys"]
    assert report["largest_objects"][0]["key"] == "mecze/poland.json"
    text = inventory.format_inventory_text(report)
    assert "poland" in text and "OK: True" in text


# --- sonda schematu ----------------------------------------------------------


def test_probe_payload_country_file_structure():
    schema = inventory.probe_payload(POLAND_PAYLOAD)
    assert schema["top_level_type"] == "object"
    assert schema["top_level_keys"] == ["generated_at", "demo", "count", "matches"]
    assert schema["provenance"]["demo"] is False
    assert schema["count_field_matches"] is True

    matches = schema["matches"]
    assert matches["records_total"] == 3
    fields = matches["fields"]
    assert fields["date"]["types"] == ["string"]
    assert fields["home"]["types"] == ["object"]
    assert fields["away"]["types"] == ["null", "object"]
    assert fields["away"]["nulls"] == 1
    assert matches["nested_object_fields"]["home"] == {"id": ["integer"], "name": ["string"]}
    assert matches["nested_object_fields"]["odds"]["1"] == ["number"]
    assert matches["date_ranges"]["date"] == {"min": "2026-07-18", "max": "2026-07-25", "count": 3}
    assert matches["categorical_fields"]["league"] == ["Ekstraklasa", "I liga"]
    assert matches["categorical_fields"]["season"] == [2026]


def test_probe_payload_detects_count_mismatch():
    payload = json.loads(json.dumps(POLAND_PAYLOAD))
    payload["count"] = 99
    assert inventory.probe_payload(payload)["count_field_matches"] is False


def test_probe_payload_top_level_list():
    schema = inventory.probe_payload([{"a": 1}, {"a": "x", "b": None}])
    assert schema["top_level_type"] == "array"
    assert schema["records"]["fields"]["a"]["types"] == ["integer", "string"]
    assert schema["records"]["fields"]["b"]["nulls"] == 1


def test_probe_key_uses_head_and_get(monkeypatch):
    client = make_client()
    report = inventory.probe_key(client, "b", "mecze/poland.json")
    assert report["head"]["size"] == 29_910_000
    assert report["head"]["content_type"] == "application/json"
    assert report["schema"]["matches"]["records_total"] == 3
    text = inventory.format_probe_text(report)
    assert "generated_at" in text and "Ekstraklasa" in text


# --- CLI ---------------------------------------------------------------------


def _set_env(monkeypatch):
    for key, value in GOOD_ENV.items():
        monkeypatch.setenv(key, value)


def test_cli_list_with_fake_client(monkeypatch, capsys):
    _set_env(monkeypatch)
    monkeypatch.setattr(inventory, "build_s3_client", lambda settings: make_client())
    exit_code = inventory.main(["--list", "--prefix", "mecze/", "--no-dotenv"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "mecze/poland.json" in out
    assert "kraje" in out


def test_cli_probe_json(monkeypatch, capsys):
    _set_env(monkeypatch)
    monkeypatch.setattr(inventory, "build_s3_client", lambda settings: make_client())
    exit_code = inventory.main(["--probe-key", "mecze/poland.json", "--no-dotenv", "--json"])
    out = capsys.readouterr().out
    payload = json.loads(out)
    assert exit_code == 0
    assert payload["ok"] is True
    assert payload["probes"][0]["schema"]["count_field_matches"] is True
    # Rekordy meczów nie trafiają do raportu sondy (tylko pola/typy/liczby).
    assert "Lech" not in out


def test_cli_probe_report_out_writes_same_report(monkeypatch, capsys, tmp_path):
    _set_env(monkeypatch)
    monkeypatch.setattr(inventory, "build_s3_client", lambda settings: make_client())
    report_file = tmp_path / "reports" / "probe.txt"
    exit_code = inventory.main(
        ["--probe-key", "mecze/poland.json", "--no-dotenv", "--report-out", str(report_file)]
    )
    out = capsys.readouterr().out
    assert exit_code == 0
    assert report_file.read_text(encoding="utf-8") == out


def test_cli_probe_missing_key_reports_failure_not_crash(monkeypatch, capsys):
    _set_env(monkeypatch)
    monkeypatch.setattr(inventory, "build_s3_client", lambda settings: make_client())
    exit_code = inventory.main(["--probe-key", "mecze/atlantis.json", "--no-dotenv"])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "mecze/atlantis.json" in captured.out
    assert "OK: False" in captured.out


def _v2_payload() -> dict:
    return {
        "generated_at": "2026-12-31T08:34:12Z",
        "demo": False,
        "count": 3,
        "matches": [
            {
                "country": "POLAND",
                "league": "Ekstraklasa",
                "stage": "Main",
                "source": "betexplorer",
                "source_match_id": "a1",
                "match_date": "2026-12-20",
                "home_team": "AEK",
                "away_team": "Nea",
                "ft_home": 2,
                "ft_away": 0,
                "ht_home": 1,
                "ht_away": 0,
                "goals": [
                    {"player": "Bajic Riad", "minute": "9", "team": "home", "penalty": False, "own_goal": False},
                    {"player": "Bajic Riad", "minute": "45+2", "team": "home", "penalty": True, "own_goal": False},
                ],
                "odds_home": 1.5,
                "odds_draw": 4.0,
                "odds_away": 6.0,
                "odds_books": 2,
                "be_odds_home": 1.5,
                "be_odds_draw": 4.0,
                "be_odds_away": 6.0,
                "be_odds_books": 2,
                "op_odds_home": None,
                "op_odds_draw": None,
                "op_odds_away": None,
                "op_odds_books": 0,
                "be_odds_by_book": [
                    {"book": "Betano.de", "home": 1.55, "draw": 4.1, "away": 6.2},
                    {"book": "Interwetten", "home": 1.5, "draw": 4.0, "away": 6.0},
                ],
            },
            {
                "country": "POLAND",
                "league": "Ekstraklasa",
                "stage": "Main",
                "source": "betexplorer",
                "source_match_id": "a1",  # duplikat celowo
                "match_date": "2026-12-21",
                "home_team": "X",
                "away_team": "Y",
                "ft_home": 1,
                "ft_away": 1,
                "ht_home": 0,
                "ht_away": 1,
                "goals": [
                    {"player": "Nowak Jan", "minute": "90+3", "team": "home", "penalty": False, "own_goal": True}
                ],
                "odds_home": 2.0,
                "odds_draw": 3.0,
                "odds_away": 3.0,
                "odds_books": 1,
                "be_odds_home": 2.1,
                "be_odds_draw": 3.1,
                "be_odds_away": 3.2,
                "be_odds_books": 1,
                "op_odds_home": None,
                "op_odds_draw": None,
                "op_odds_away": None,
                "op_odds_books": 0,
                "be_odds_by_book": [],
            },
            {
                "country": "POLAND",
                "league": "I liga",
                "stage": "Main",
                "source": "betexplorer",
                "source_match_id": "b2",
                "match_date": "2027-01-05",
                "home_team": "Z",
                "away_team": "W",
                "ft_home": None,
                "ft_away": None,
                "ht_home": None,
                "ht_away": None,
                "goals": [],
                "odds_home": 1.8,
                "odds_draw": 3.4,
                "odds_away": 4.2,
                "odds_books": 1,
                "be_odds_home": None,
                "be_odds_draw": None,
                "be_odds_away": None,
                "be_odds_books": 0,
                "op_odds_home": None,
                "op_odds_draw": None,
                "op_odds_away": None,
                "op_odds_books": 0,
                "be_odds_by_book": [],
            },
        ],
    }


def test_probe_v2_goals_odds_duplicates():
    schema = inventory.probe_payload(_v2_payload(), full_scan=True)
    records = schema["matches"]
    goals = records["goals"]
    assert goals["entries_total"] == 3
    assert goals["completeness"] == {"exact": 1, "partial": 1, "unplayed_empty": 1}
    assert goals["deficit_len_minus_ft"] == {"-1": 1, "0": 1}
    assert goals["minute_formats"] == {"digits": 1, "stoppage": 2}
    assert goals["minute_base_max"] == 90
    assert goals["stoppage_max"] == 3
    assert goals["penalty_true"] == 1
    assert goals["own_goal_true"] == 1
    assert goals["distinct_players"] == 2
    assert goals["element_key_sets"][0]["keys"] == ["minute", "own_goal", "penalty", "player", "team"]

    odds = records["odds"]
    assert odds["groups"]["odds"]["complete_triples"] == 3
    assert odds["groups"]["be_odds"]["complete_triples"] == 2
    assert odds["groups"]["op_odds"]["complete_triples"] == 0
    assert odds["comparisons"]["odds_vs_be"] == {"comparable": 2, "equal": 1}
    assert odds["comparisons"]["be_vs_by_book_max"] == {"comparable": 1, "equal": 0}
    assert odds["by_book"]["distinct_books"] == 2
    assert odds["by_book"]["be_odds_books_consistent"] == 2

    duplicates = records["duplicates"]
    assert duplicates["distinct"] == 2
    assert duplicates["duplicate_ids_count"] == 1
    assert duplicates["duplicate_extra_records"] == 1
    # Rekordy a1 różnią się datą, drużynami i wynikiem — to nie kopie.
    assert duplicates["duplicate_groups_by_source_id"] == 1
    assert duplicates["identical_groups"] == 0
    assert duplicates["differing_groups"] == 1
    assert duplicates["same_date_and_teams_groups"] == 0
    assert duplicates["same_date_teams_and_score_groups"] == 0
    assert duplicates["differing_key_field_groups"]["match_date"] == 1
    assert duplicates["differing_key_field_groups"]["ft_home"] == 1

    assert records["candidate_distinct_counts"]["league"] == 2
    assert records["candidate_distinct_values"]["league"] == ["Ekstraklasa", "I liga"]
    assert records["date_ranges"]["match_date"]["max"] == "2027-01-05"
    assert records["records_scanned"] == 3


def test_duplicate_comparison_identical_and_same_fixture():
    base = {
        "source": "betexplorer",
        "source_match_id": "x1",
        "match_date": "2026-01-01",
        "home_team": "A",
        "away_team": "B",
        "ht_home": 1,
        "ht_away": 0,
        "ft_home": 2,
        "ft_away": 0,
        "odds_home": 1.5,
    }
    same_fixture = dict(base, odds_home=1.6)
    other = dict(base, source_match_id="x2")
    stats = inventory._duplicate_stats([base, dict(base), same_fixture, dict(same_fixture), other])
    assert stats["duplicate_groups_by_source_id"] == 1
    # Grupa x1: 4 rekordy, ta sama data/drużyny/wynik, różny tylko kurs.
    assert stats["group_sizes"] == {"4": 1}
    assert stats["identical_groups"] == 0
    assert stats["same_date_and_teams_groups"] == 1
    assert stats["same_date_teams_and_score_groups"] == 1
    assert stats["differing_any_field_groups_top"] == {"odds_home": 1}


def test_cli_missing_config_returns_2(monkeypatch, capsys):
    for key in GOOD_ENV:
        monkeypatch.delenv(key, raising=False)
    exit_code = inventory.main(["--list", "--no-dotenv"])
    assert exit_code == 2
    assert "TIGRIS_BUCKET" in capsys.readouterr().err
