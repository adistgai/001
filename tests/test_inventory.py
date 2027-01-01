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


def test_cli_probe_missing_key_reports_failure_not_crash(monkeypatch, capsys):
    _set_env(monkeypatch)
    monkeypatch.setattr(inventory, "build_s3_client", lambda settings: make_client())
    exit_code = inventory.main(["--probe-key", "mecze/atlantis.json", "--no-dotenv"])
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "mecze/atlantis.json" in captured.out
    assert "OK: False" in captured.out


def test_cli_missing_config_returns_2(monkeypatch, capsys):
    for key in GOOD_ENV:
        monkeypatch.delenv(key, raising=False)
    exit_code = inventory.main(["--list", "--no-dotenv"])
    assert exit_code == 2
    assert "TIGRIS_BUCKET" in capsys.readouterr().err
