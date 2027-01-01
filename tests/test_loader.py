"""Testy loadera/normalizatora — fake klient S3, bez sieci."""

import io
import json

import src.loader as loader_module
from src.loader import canonicalize_record, load_country_payload, run_loader

GOOD_ENV = {
    "TIGRIS_ENDPOINT": "https://t3.storage.example.test",
    "TIGRIS_REGION": "auto",
    "TIGRIS_ACCESS_KEY_ID": "test-access-key-id",
    "TIGRIS_SECRET_ACCESS_KEY": "test-secret-access-key",
    "TIGRIS_BUCKET": "mecze-archiwum-test",
}

# Wzorcowy rekord na bazie struktury z mecze/cyprus.json (AEK Larnaca 5:0).
SAMPLE_RECORD = {
    "country": "CYPRUS",
    "league": "Cyprus League",
    "stage": "Main",
    "match_date": "2026-12-20",
    "home_team": "AEK Larnaca",
    "away_team": "Nea Salamis",
    "ht_home": 3,
    "ht_away": 0,
    "ft_home": 5,
    "ft_away": 0,
    "odds_home": 1.46,
    "odds_draw": 4.05,
    "odds_away": 6.05,
    "odds_books": 4,
    "be_odds_home": 1.46,
    "be_odds_draw": 4.05,
    "be_odds_away": 6.05,
    "be_odds_books": 4,
    "op_odds_home": None,
    "op_odds_draw": None,
    "op_odds_away": None,
    "op_odds_books": 0,
    "kickoff_time": "14:00",
    "source": "betexplorer",
    "source_match_id": "fqfqzrGM",
    "match_url": "https://www.betexplorer.com/football/cyprus/cyprus-league/aek-larnaca-nea-salamis/fqfqzrGM/",
    "goals": [
        {"player": "Bajic Riad", "minute": "9", "team": "home", "penalty": False, "own_goal": False},
        {"player": "Bajic Riad", "minute": "36", "team": "home", "penalty": False, "own_goal": False},
        {"player": "Milicevic Hrvoje", "minute": "41", "team": "home", "penalty": False, "own_goal": False},
        {"player": "Naoum Giorgos", "minute": "81", "team": "home", "penalty": False, "own_goal": False},
        {"player": "Trica Atanas", "minute": "89", "team": "home", "penalty": False, "own_goal": False},
    ],
    "be_odds_by_book": [
        {"book": "bet-at-home.de", "home": 1.43, "draw": 3.9, "away": 5.75},
        {"book": "Betano.de", "home": 1.5, "draw": 4.1, "away": 6.3},
    ],
}


def record_copy(**overrides):
    import copy

    record = copy.deepcopy(SAMPLE_RECORD)
    record.update(overrides)
    return record


class FakeS3Client:
    """Stub z get_object/head_object/put_object/list (paginator)."""

    def __init__(self, objects: dict[str, bytes]):
        self.objects = dict(objects)
        self.put_calls: list[tuple[str, str, bytes]] = []

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, *, Bucket, Key):
        return {
            "ContentLength": len(self.objects[Key]),
            "ContentType": "application/json",
            "LastModified": "2027-01-01T16:02:00Z",
        }

    def put_object(self, *, Bucket, Key, Body, ContentType=None):
        raw = Body if isinstance(Body, bytes) else str(Body).encode("utf-8")
        self.objects[Key] = raw
        self.put_calls.append((Bucket, Key, raw))
        return {}

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        objects = self.objects

        class Paginator:
            def paginate(self_inner, *, Bucket, Prefix=""):
                yield {
                    "Contents": [
                        {"Key": key, "Size": len(value), "LastModified": "2027-01-01T16:02:00Z"}
                        for key, value in objects.items()
                        if key.startswith(Prefix)
                    ]
                }

        return Paginator()


def encode(payload) -> bytes:
    return json.dumps(payload).encode("utf-8")


def poland_payload(records=None):
    return {
        "generated_at": "2026-12-31T08:34:12Z",
        "demo": False,
        "count": len(records or [SAMPLE_RECORD]),
        "matches": records or [SAMPLE_RECORD],
    }


MANIFEST = {"poland": {"date": "2026-12-31", "note": "FAZA 2", "origin": "local-de"}}


def make_client(records=None, manifest=MANIFEST) -> FakeS3Client:
    return FakeS3Client(
        {
            "mecze/poland.json": encode(poland_payload(records)),
            "mecze/_provenance.json": encode(manifest),
        }
    )


# --- canonicalize_record ------------------------------------------------------


def test_canonicalize_complete_record_from_sample():
    canonical, errors, warnings = canonicalize_record(
        SAMPLE_RECORD, country_slug="cyprus", source_key="mecze/cyprus.json"
    )
    assert errors == []
    assert warnings == []
    assert canonical is not None
    assert canonical["match_id"] == "betexplorer:fqfqzrGM"
    assert canonical["played"] is True
    assert canonical["result_ht"] == "1"
    assert canonical["result_ft"] == "1"
    assert canonical["total_goals_ft"] == 5
    assert canonical["second_half_home"] == 2
    assert canonical["second_half_away"] == 0
    assert canonical["btts_ft"] is False
    assert canonical["clean_sheet_home"] is True
    assert canonical["scorers_completeness"] == "exact"
    assert canonical["missing_goals_vs_ft"] == 0
    assert canonical["goals"][0]["player"] == "Bajic Riad"
    assert canonical["goals"][0]["minute_base"] == 9
    assert canonical["goals"][0]["team"] == "AEK Larnaca"
    assert canonical["be_odds_by_book"][1]["book"] == "Betano.de"
    assert canonical["op_odds"]["home"] is None


def test_canonicalize_stoppage_minute_and_partial_scorers():
    record = record_copy()
    record["goals"] = [
        {"player": "Nowak Jan", "minute": "45+2", "team": "away", "penalty": True, "own_goal": False}
    ]
    canonical, errors, _warnings = canonicalize_record(
        record, country_slug="cyprus", source_key="mecze/cyprus.json"
    )
    assert errors == []
    assert canonical["scorers_completeness"] == "partial"
    assert canonical["missing_goals_vs_ft"] == 4
    assert canonical["goals"][0]["minute_base"] == 45
    assert canonical["goals"][0]["stoppage"] == 2
    assert canonical["goals"][0]["penalty"] is True


def test_canonicalize_unplayed_and_missing_scorers():
    unplayed = record_copy(ft_home=None, ft_away=None, ht_home=None, ht_away=None, goals=[])
    canonical, errors, _w = canonicalize_record(unplayed, country_slug="cyprus", source_key="k")
    assert errors == []
    assert canonical["played"] is False
    assert canonical["scorers_completeness"] == "unplayed"
    assert canonical["result_ft"] is None

    played_no_goals = record_copy(goals=[])
    canonical2, errors2, _w2 = canonicalize_record(played_no_goals, country_slug="cyprus", source_key="k")
    assert errors2 == []
    assert canonical2["scorers_completeness"] == "missing"


def test_canonicalize_rejects_inconsistent_scores():
    bad = record_copy(ht_home=6)  # HT > FT for home
    canonical, errors, _w = canonicalize_record(bad, country_slug="cyprus", source_key="k")
    assert canonical is None
    assert "ht_greater_than_ft" in errors

    bad_date = record_copy(match_date="not-a-date")
    canonical2, errors2, _w2 = canonicalize_record(bad_date, country_slug="cyprus", source_key="k")
    assert canonical2 is None
    assert any(e.startswith("invalid_match_date") for e in errors2)


def test_canonicalize_invalid_odds_become_none_with_warning():
    record = record_copy(odds_home=0.95, be_odds_draw="x")
    canonical, errors, warnings = canonicalize_record(record, country_slug="cyprus", source_key="k")
    assert errors == []
    assert canonical["odds"]["home"] is None
    assert canonical["be_odds"]["draw"] is None
    assert any(w.startswith("invalid_odds") for w in warnings)


# --- load_country_payload / run_loader ----------------------------------------


def test_load_country_payload_envelope_and_report():
    envelope, report = load_country_payload(
        encode(poland_payload()),
        country_slug="poland",
        source_key="mecze/poland.json",
        manifest_entry=MANIFEST["poland"],
    )
    assert envelope["schema_version"] == 1
    assert envelope["count"] == 1
    assert envelope["manifest_entry"]["origin"] == "local-de"
    assert envelope["source_sha256"]
    assert report["accepted"] == 1 and report["rejected"] == 0
    assert report["duplicate_groups"] == 0 and report["duplicate_extra_records"] == 0
    assert envelope["matches"][0]["duplicate"] is False
    assert envelope["matches"][0]["duplicate_group_size"] == 1
    assert report["count_field_matches"] is True
    assert report["output_key"] == "normalized/v1/poland.json"


def test_run_loader_dry_run_writes_nothing():
    client = make_client()
    report = run_loader(client, "bucket", ["poland"], write=False)
    assert report["ok"] is True
    assert report["dry_run"] is True
    assert client.put_calls == []
    assert report["countries"][0]["written"] is False


def test_run_loader_write_mode_puts_normalized():
    client = make_client()
    report = run_loader(client, "bucket", ["poland"], write=True)
    assert report["ok"] is True
    assert len(client.put_calls) == 1
    bucket, key, raw = client.put_calls[0]
    assert (bucket, key) == ("bucket", "normalized/v1/poland.json")
    envelope = json.loads(raw.decode("utf-8"))
    assert envelope["matches"][0]["match_id"] == "betexplorer:fqfqzrGM"


def test_run_loader_keeps_duplicates_marked():
    duplicate = record_copy()
    client = make_client(records=[SAMPLE_RECORD, duplicate])
    # Decyzja użytkownika: duplikaty zostają zachowane i oznaczone, nie odrzucane.
    report = run_loader(client, "bucket", ["poland"], write=True)
    country = report["countries"][0]
    assert report["ok"] is True
    assert country["accepted"] == 2
    assert country["rejected"] == 0
    assert "duplicate_match_id" not in country["rejection_reasons"]
    assert country["duplicate_groups"] == 1
    assert country["duplicate_extra_records"] == 1
    assert len(client.put_calls) == 1
    envelope = json.loads(client.put_calls[0][2].decode("utf-8"))
    first, second = envelope["matches"]
    assert first["duplicate"] is False
    assert first["duplicate_index"] == 0
    assert first["duplicate_group_size"] == 2
    assert second["duplicate"] is True
    assert second["duplicate_index"] == 1
    assert second["duplicate_group_size"] == 2


def test_derive_country_slugs_excludes_provenance():
    client = make_client()
    client.objects["mecze/england.json"] = b"{}"
    client.objects["mecze/_provenance.json"] = b"{}"
    assert loader_module.derive_country_slugs(client, "bucket") == ["england", "poland"]


# --- CLI -----------------------------------------------------------------------


def test_cli_dry_run_with_fake_client(monkeypatch, capsys):
    for key, value in GOOD_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(loader_module, "build_s3_client", lambda settings: make_client())
    exit_code = loader_module.main(["--country", "poland", "--dry-run", "--no-dotenv"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "poland" in out and "written=False" in out


def test_cli_report_out_writes_same_report(monkeypatch, capsys, tmp_path):
    for key, value in GOOD_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(loader_module, "build_s3_client", lambda settings: make_client())
    report_file = tmp_path / "reports" / "loader.txt"
    exit_code = loader_module.main(
        ["--country", "poland", "--dry-run", "--no-dotenv", "--report-out", str(report_file)]
    )
    out = capsys.readouterr().out
    assert exit_code == 0
    assert report_file.read_text(encoding="utf-8") == out


def test_cli_missing_config_returns_2(monkeypatch, capsys):
    for key in GOOD_ENV:
        monkeypatch.delenv(key, raising=False)
    assert loader_module.main(["--country", "poland", "--no-dotenv"]) == 2
    assert "TIGRIS_BUCKET" in capsys.readouterr().err
