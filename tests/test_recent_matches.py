"""Testy snapshotu ostatnich meczów — fake klient S3, bez sieci."""

import io
import json

import pytest

from src.recent_matches import main, recent_rows, run_recent_matches


def rec(date, home="Alpha", away="Beta", ft_home=2, ft_away=1, **overrides):
    base = {
        "match_date": date,
        "league": "Premier League",
        "home_team": home,
        "away_team": away,
        "ht_home": 1,
        "ht_away": 0,
        "ft_home": ft_home,
        "ft_away": ft_away,
        "duplicate": False,
        "match_id": f"src:{date}:{home}:{away}",
    }
    base.update(overrides)
    return base


class FakeS3Client:
    def __init__(self, objects):
        self.objects = dict(objects)

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def list_objects_v2(self, *, Bucket, Prefix):
        return {
            "Contents": [
                {"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)
            ]
        }


def envelope(*records):
    payload = {"source_key": "normalized/v1/x.json", "matches": list(records)}
    return json.dumps(payload).encode("utf-8")


def test_recent_rows_latest_first_limit_and_filters():
    records = [
        rec("2026-01-01", home="Old"),
        rec("2026-03-01", home="Newest"),
        rec("2026-02-01", home="Middle"),
        rec("2026-04-01", home="DuplicateNewest", duplicate=True),
        rec("2026-05-01", home="Unplayed", ft_home=None, ft_away=None),
    ]
    rows = recent_rows(records, per_country=2)
    assert [row[2] for row in rows] == ["Newest", "Middle"]
    assert rows[0] == ["2026-03-01", "Premier League", "Newest", "Beta", 1, 0, 2, 1]
    with_dupes = recent_rows(records, per_country=1, include_duplicates=True)
    assert with_dupes[0][2] == "DuplicateNewest"


def test_recent_rows_missing_ht_becomes_nulls():
    rows = recent_rows([rec("2026-01-01", ht_home=None, ht_away=None)], per_country=5)
    assert rows[0][4:6] == [None, None]


def test_run_recent_matches_all_countries_and_failure_continues():
    client = FakeS3Client(
        {
            "normalized/v1/poland.json": envelope(
                rec("2026-01-02", home="Legia", league="Ekstraklasa"),
                rec("2026-01-01", home="Lech", league="Ekstraklasa"),
            ),
            # Brak klucza cyprus.json w obiektach -> get_object KeyError dla tego kraju.
            "normalized/v1/england.json": envelope(rec("2026-02-01")),
        }
    )
    # derive slugs widzi poland+england z listingu; cyprus dokładamy ręcznie.
    report = run_recent_matches(
        client, "bucket", ["poland", "cyprus", "england"], per_country=1
    )
    assert report["ok"] is False
    assert report["countries"]["poland"] == [
        ["2026-01-02", "Ekstraklasa", "Legia", "Beta", 1, 0, 2, 1]
    ]
    assert report["countries"]["england"][0][0] == "2026-02-01"
    assert any(f.startswith("cyprus:") for f in report["failures"])


def test_cli_requires_country_selection():
    with pytest.raises(SystemExit):
        main([])
