"""Testy loadera do Supabase — fake klient S3 + fake opener HTTP, bez sieci."""

import io
import json
import urllib.error

import pytest

from src.supabase_load import (
    SupabaseConfigError,
    SupabaseRestClient,
    duplicates_from_payload,
    format_text,
    get_supabase_settings,
    main,
    match_row,
    rows_from_payload,
    run_supabase_load,
    synthetic_match_id,
)

SERVICE_KEY = "super-secret-service-key"
SUPABASE_URL = "https://proj.supabase.co"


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
        "kickoff_time": "18:00",
        "be_odds": {"home": 2.1, "draw": 3.4, "away": 3.8},
    }
    base.update(overrides)
    return base


class FakeS3Client:
    def __init__(self, objects):
        self.objects = dict(objects)

    def get_object(self, *, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, *, Bucket, Key, Body, ContentType=None):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.encode("utf-8")

    def list_objects_v2(self, *, Bucket, Prefix):
        return {
            "Contents": [
                {"Key": key} for key in sorted(self.objects) if key.startswith(Prefix)
            ]
        }


def envelope(*records):
    return json.dumps({"matches": list(records)}).encode("utf-8")


class FakeResponse:
    def __init__(self, status=201):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b""


class FakeOpener:
    """Udaje urllib.request.urlopen: przechwytuje żądania, czasem rzuca 503."""

    def __init__(self, *, fail_times=0, status=201):
        self.requests = []
        self.fail_times = fail_times
        self.status = status
        self.calls = 0

    def __call__(self, request, timeout=None):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise urllib.error.HTTPError(
                request.full_url, 503, "err", {}, io.BytesIO(b"boom")
            )
        self.requests.append(request)
        return FakeResponse(self.status)


def headers_of(request):
    return {k.lower(): v for k, v in request.headers.items()}


def body_of(request):
    return json.loads(request.data.decode("utf-8"))


def make_client(opener):
    return SupabaseRestClient(SUPABASE_URL, SERVICE_KEY, opener=opener, sleep=lambda _s: None)


# ---------------------------------------------------------------------------
# Mapowanie rekordu na wiersz
# ---------------------------------------------------------------------------


def test_match_row_maps_fields_and_odds():
    row = match_row(rec("2026-01-05"), "poland")
    assert row == {
        "country": "poland",
        "match_id": "src:2026-01-05:Alpha:Beta",
        "date": "2026-01-05",
        "league": "Premier League",
        "home": "Alpha",
        "away": "Beta",
        "ht_home": 1,
        "ht_away": 0,
        "ft_home": 2,
        "ft_away": 1,
        "played": True,
        "kickoff_time": "18:00",
        "odds_home": 2.1,
        "odds_draw": 3.4,
        "odds_away": 3.8,
    }


def test_match_row_skips_unplayed_and_invalid():
    assert match_row(rec("2026-01-05", ft_home=None, ft_away=None), "poland") is None
    assert match_row(rec("2026-1-5"), "poland") is None  # zły format daty
    assert match_row(rec("2026-01-05", home="  "), "poland") is None
    row = match_row(rec("2026-01-05", ht_home=None, ht_away=None, be_odds=None), "poland")
    assert row["ht_home"] is None and row["odds_home"] is None


def test_match_row_synthetic_id_when_missing():
    record = rec("2026-01-05")
    del record["match_id"]
    row = match_row(record, "poland")
    assert row["match_id"].startswith("syn:")
    assert row["match_id"] == synthetic_match_id(
        "poland", "2026-01-05", "Premier League", "Alpha", "Beta"
    )


def test_rows_from_payload_filters_duplicates_and_limits_latest():
    payload = {
        "matches": [
            rec("2026-01-01", home="Old"),
            rec("2026-03-01", home="Newest"),
            rec("2026-02-01", home="Middle"),
            rec("2026-04-01", home="Dupe", duplicate=True),
            rec("2026-05-01", home="Unplayed", ft_home=None, ft_away=None),
        ]
    }
    rows, stats = rows_from_payload(payload, "poland", limit=2)
    assert [r["home"] for r in rows] == ["Newest", "Middle"]
    assert stats == {
        "records_in_file": 5,
        "duplicates_skipped": 1,
        "skipped_unplayed_or_invalid": 1,
        "duplicate_match_ids_deduped": 0,
        "unplayed_included": 0,
    }
    rows_all, _ = rows_from_payload(payload, "poland", include_duplicates=True)
    assert len(rows_all) == 4


# ---------------------------------------------------------------------------
# Ładunek: dry-run, batch'e, ponawianie, kontynuacja po błędzie kraju
# ---------------------------------------------------------------------------


def test_run_dry_run_never_calls_supabase():
    opener = FakeOpener()
    client_s3 = FakeS3Client(
        {"normalized/v1/poland.json": envelope(rec("2026-01-05"), rec("2026-01-06"))}
    )
    report = run_supabase_load(client_s3, "bucket", ["poland"], make_client(opener), dry_run=True)
    assert opener.calls == 0
    assert report["ok"] is True
    assert report["dry_run"] is True
    assert report["totals"] == {
        "countries": 1,
        "rows": 2,
        "upserted": 0,
        "duplicates_extracted": 0,
        "unplayed_included": 0,
    }


def test_run_write_batches_headers_and_url():
    opener = FakeOpener()
    client_s3 = FakeS3Client(
        {
            "normalized/v1/poland.json": envelope(
                rec("2026-01-01", home="A"),
                rec("2026-01-02", home="B"),
                rec("2026-01-03", home="C"),
            )
        }
    )
    report = run_supabase_load(
        client_s3, "bucket", ["poland"], make_client(opener), batch_size=2, dry_run=False
    )
    assert report["ok"] is True
    assert report["totals"]["upserted"] == 3
    assert len(opener.requests) == 2  # batch 2 + 1
    first = opener.requests[0]
    assert first.full_url == (
        "https://proj.supabase.co/rest/v1/matches?on_conflict=country,match_id"
    )
    headers = headers_of(first)
    assert headers["apikey"] == SERVICE_KEY
    assert headers["authorization"] == f"Bearer {SERVICE_KEY}"
    assert "merge-duplicates" in headers["prefer"]
    payload = body_of(first)
    assert len(payload) == 2
    assert all(r["country"] == "poland" for r in payload)


def test_upsert_retries_on_503_then_succeeds():
    opener = FakeOpener(fail_times=1)
    client = make_client(opener)
    assert client.upsert([match_row(rec("2026-01-05"), "poland")]) == 1
    assert opener.calls == 2


def test_country_failure_continues_and_report_hides_key():
    opener = FakeOpener()
    client_s3 = FakeS3Client(
        {"normalized/v1/poland.json": envelope(rec("2026-01-05"))}
    )
    report = run_supabase_load(
        client_s3,
        "bucket",
        ["poland", "ghostland"],
        make_client(opener),
        dry_run=False,
    )
    assert report["ok"] is False
    assert [d["country_slug"] for d in report["details"]] == ["poland"]
    assert report["failures"] and report["failures"][0].startswith("ghostland:")
    blob = json.dumps(report, ensure_ascii=False) + format_text(report)
    assert SERVICE_KEY not in blob
    assert report["supabase_host"] == "proj.supabase.co"


# ---------------------------------------------------------------------------
# Konfiguracja env + CLI
# ---------------------------------------------------------------------------


def test_get_supabase_settings_alias_and_missing():
    url, key = get_supabase_settings(
        {"SUPABASE_URL": SUPABASE_URL + "/", "SUPABASE_SERVICE_ROLE_KEY": "k"}
    )
    assert (url, key) == (SUPABASE_URL, "k")
    with pytest.raises(SupabaseConfigError) as excinfo:
        get_supabase_settings({})
    assert excinfo.value.missing == ["SUPABASE_URL", "SUPABASE_SERVICE_KEY"]


def _set_tigris_env(monkeypatch):
    monkeypatch.setenv("TIGRIS_ENDPOINT", "https://t3.storage.dev")
    monkeypatch.setenv("TIGRIS_REGION", "auto")
    monkeypatch.setenv("TIGRIS_ACCESS_KEY_ID", "AKID")
    monkeypatch.setenv("TIGRIS_SECRET_ACCESS_KEY", "SEKRET")
    monkeypatch.setenv("TIGRIS_BUCKET", "bucket")


def test_main_missing_supabase_returns_2(monkeypatch):
    _set_tigris_env(monkeypatch)
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    assert main(["--country", "poland", "--no-dotenv"]) == 2


def test_main_dry_run_ok(monkeypatch, capsys):
    _set_tigris_env(monkeypatch)
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", SERVICE_KEY)
    monkeypatch.setattr("src.supabase_load.build_s3_client", lambda settings: object())
    monkeypatch.setattr(
        "src.supabase_load.get_json",
        lambda client, bucket, key: {"matches": [rec("2026-01-05")]},
    )
    assert main(["--country", "poland", "--no-dotenv"]) == 0
    out = capsys.readouterr().out
    assert "poland" in out and "DRY-RUN" in out
    assert SERVICE_KEY not in out


def test_match_row_rejects_impossible_date_and_sanitizes_text():
    assert match_row(rec("2026-02-30"), "poland") is None  # 30 lutego nie istnieje
    row = match_row(rec("2026-01-05", home="Al\x00pha"), "poland")
    assert row["home"] == "Alpha"


def test_odds_inf_becomes_none():
    row = match_row(
        rec("2026-01-05", be_odds={"home": float("inf"), "draw": 3.0, "away": float("nan")}),
        "poland",
    )
    assert row["odds_home"] is None and row["odds_draw"] == 3.0 and row["odds_away"] is None


def test_rows_dedupe_same_match_id_keeps_last():
    payload = {
        "matches": [
            rec("2026-01-05", ft_home=2),
            rec("2026-01-05", ft_home=5),
        ]
    }
    rows, stats = rows_from_payload(payload, "poland")
    assert len(rows) == 1 and rows[0]["ft_home"] == 5
    assert stats["duplicate_match_ids_deduped"] == 1


class BadRowOpener:
    """Odrzuca (400) każdą paczkę zawierającą wiersz z home == 'Bad'."""

    def __init__(self):
        self.requests = []

    def __call__(self, request, timeout=None):
        payload = json.loads(request.data.decode("utf-8"))
        if any(r["home"] == "Bad" for r in payload):
            raise urllib.error.HTTPError(
                request.full_url, 400, "bad row", {}, io.BytesIO(b"bad")
            )
        self.requests.append(request)
        return FakeResponse(201)


def test_run_write_bisects_bad_row_instead_of_losing_country():
    opener = BadRowOpener()
    client_s3 = FakeS3Client(
        {
            "normalized/v1/poland.json": envelope(
                rec("2026-01-01", home="A"),
                rec("2026-01-02", home="Bad"),
                rec("2026-01-03", home="C"),
                rec("2026-01-04", home="D"),
            )
        }
    )
    report = run_supabase_load(
        client_s3, "bucket", ["poland"], make_client(opener), batch_size=4, dry_run=False
    )
    assert report["ok"] is True
    detail = report["details"][0]
    assert detail["upserted"] == 3
    assert detail["skipped_bad_rows"] == 1


def test_duplicates_from_payload_only_marked():
    payload = {
        "matches": [
            rec("2026-01-01"),
            rec("2026-01-02", duplicate=True),
            rec("2026-01-03", duplicate=True),
        ]
    }
    dupes = duplicates_from_payload(payload)
    assert [d["match_id"] for d in dupes] == [
        "src:2026-01-02:Alpha:Beta",
        "src:2026-01-03:Alpha:Beta",
    ]


def test_run_write_duplicates_writes_separate_file():
    opener = FakeOpener()
    client_s3 = FakeS3Client(
        {
            "normalized/v1/poland.json": envelope(
                rec("2026-01-01"),
                rec("2026-01-02", duplicate=True),
                rec("2026-01-03", duplicate=True),
            )
        }
    )
    report = run_supabase_load(
        client_s3,
        "bucket",
        ["poland"],
        make_client(opener),
        dry_run=False,
        write_duplicates=True,
    )
    assert report["ok"] is True
    assert report["totals"]["rows"] == 1
    assert report["totals"]["duplicates_extracted"] == 2
    saved = json.loads(client_s3.objects["duplicates/v1/poland.json"].decode("utf-8"))
    assert saved["kind"] == "duplicate_records"
    assert saved["count"] == 2
    assert len(saved["matches"]) == 2
    assert all(m["duplicate"] for m in saved["matches"])
    assert report["details"][0]["duplicates_file"] == "duplicates/v1/poland.json"


def test_run_write_duplicates_dry_run_writes_nothing():
    opener = FakeOpener()
    client_s3 = FakeS3Client(
        {
            "normalized/v1/poland.json": envelope(
                rec("2026-01-01"),
                rec("2026-01-02", duplicate=True),
            )
        }
    )
    report = run_supabase_load(
        client_s3,
        "bucket",
        ["poland"],
        make_client(opener),
        dry_run=True,
        write_duplicates=True,
    )
    assert "duplicates/v1/poland.json" not in client_s3.objects
    assert report["totals"]["duplicates_extracted"] == 0
    assert report["details"][0]["duplicates_in_file"] == 1
    assert report["details"][0]["duplicates_file"] is None


def test_match_row_include_unplayed():
    record = rec("2026-01-05", ft_home=None, ft_away=None)
    assert match_row(record, "poland") is None
    row = match_row(record, "poland", include_unplayed=True)
    assert row["ft_home"] is None and row["ft_away"] is None
    assert row["played"] is False


def test_rows_from_payload_include_unplayed_counts():
    payload = {
        "matches": [
            rec("2026-01-01"),
            rec("2026-01-02", ft_home=None, ft_away=None),
        ]
    }
    rows, stats = rows_from_payload(payload, "poland", include_unplayed=True)
    assert len(rows) == 2
    assert stats["unplayed_included"] == 1
    assert stats["skipped_unplayed_or_invalid"] == 0
