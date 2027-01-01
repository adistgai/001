"""Ładowanie meczów z ``normalized/v1`` (Tigris) do Supabase (Postgres).

Czyta pliki ``normalized/v1/<kraj>.json`` (tylko odczyt) i upsertuje chude
wiersze meczów do tabeli ``public.matches`` przez PostgREST (REST API
Supabase) — standardowy httplib, bez nowych zależności. Schemat tabeli
(indeksy + RLS) jest w ``sql/supabase_schema.sql`` i trzeba go najpierw
wkleić w SQL Editorze Supabase.

Bezpieczeństwo: klucz ``service_role`` (env ``SUPABASE_SERVICE_KEY``, alias
``SUPABASE_SERVICE_ROLE_KEY``) istnieje tylko lokalnie / w GitHub Secrets
CI. Nigdy nie trafia do raportów ani na stronę — strona używa klucza
``anon`` wyłącznie do odczytu (RLS select-only).

Przykłady::

    python -m src.supabase_load --country poland                 # dry-run
    python -m src.supabase_load --country poland --write         # zapis testowy
    python -m src.supabase_load --all-countries --write          # pełny ładunek

Kody wyjścia: 0 = OK, 1 = błąd kraju/zapisu, 2 = brak konfiguracji.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import date as _cal_date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from src.recent_matches import (
    _DATE_RE,
    NORMALIZED_PREFIX,
    _clean_str,
    _is_int,
    derive_country_slugs,
)
from src.tigris_client import (
    MissingConfigError,
    build_s3_client,
    format_config_report,
    get_json,
    load_dotenv,
    put_json,
)

SUPABASE_URL_ENV = "SUPABASE_URL"
SUPABASE_KEY_ENV = "SUPABASE_SERVICE_KEY"
SUPABASE_KEY_ALIASES = ("SUPABASE_SERVICE_KEY", "SUPABASE_SERVICE_ROLE_KEY")
DEFAULT_BATCH_SIZE = 1000
MAX_BATCH_SIZE = 5000
DUPLICATES_PREFIX = "duplicates/v1/"
_REQUEST_TIMEOUT = 120


class SupabaseConfigError(Exception):
    """Brak wymaganej konfiguracji Supabase (nazwy zmiennych, bez wartości)."""

    def __init__(self, missing: Sequence[str]) -> None:
        super().__init__(", ".join(missing))
        self.missing = list(missing)


class SupabaseLoadError(Exception):
    """Błąd zapisu do Supabase (treść odpowiedzi API, nigdy klucze)."""


def get_supabase_settings(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """(SUPABASE_URL, service_key) z env; rzuca SupabaseConfigError gdy brak."""
    import os

    env = os.environ if environ is None else environ
    url = (env.get(SUPABASE_URL_ENV) or "").strip().rstrip("/")
    key = ""
    for name in SUPABASE_KEY_ALIASES:
        key = (env.get(name) or "").strip()
        if key:
            break
    missing = []
    if not url:
        missing.append(SUPABASE_URL_ENV)
    if not key:
        missing.append(SUPABASE_KEY_ENV)
    if missing:
        raise SupabaseConfigError(missing)
    return url, key


def _odds_value(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    result = float(value)
    return result if math.isfinite(result) else None


def _clean_text(value: Any) -> str | None:
    """Czyszczenie tekstu do Postgrasa: bez NUL-i (odrzuca je typ text)."""
    text = _clean_str(value)
    if text is None:
        return None
    text = text.replace("\x00", "").strip()
    return text or None


def _valid_calendar_date(value: str) -> bool:
    try:
        _cal_date.fromisoformat(value)
    except ValueError:
        return False
    return True


def synthetic_match_id(country: str, date: str, league: str, home: str, away: str) -> str:
    """Deterministyczne zastępcze id, gdy rekord nie ma ``match_id``."""
    digest = hashlib.sha1(f"{country}|{date}|{league}|{home}|{away}".encode()).hexdigest()
    return f"syn:{digest[:24]}"


def match_row(
    record: Mapping[str, Any], country_slug: str, *, include_unplayed: bool = False
) -> dict[str, Any] | None:
    """Rekord kanoniczny -> wiersz tabeli ``matches`` albo None, gdy się nie kwalifikuje.

    Domyślnie tylko mecze z wynikiem FT. Z ``include_unplayed=True`` także
    nierozegrane (FT NULL, ``played=False``) — wymagają migracji schematu
    z ``sql/supabase_schema.sql`` (kolumny FT bez NOT NULL)."""
    date_str = _clean_str(record.get("match_date"))
    if (
        date_str is None
        or not _DATE_RE.match(date_str)
        or not _valid_calendar_date(date_str)
    ):
        return None
    home = _clean_text(record.get("home_team"))
    away = _clean_text(record.get("away_team"))
    if home is None or away is None:
        return None
    league = _clean_text(record.get("league")) or "?"
    ft_home_raw, ft_away_raw = record.get("ft_home"), record.get("ft_away")
    if _is_int(ft_home_raw) and _is_int(ft_away_raw):
        ft_home, ft_away, played = ft_home_raw, ft_away_raw, True
    elif include_unplayed:
        ft_home, ft_away, played = None, None, False
    else:
        return None
    ht_home_raw, ht_away_raw = record.get("ht_home"), record.get("ht_away")
    ht_pair = (
        [ht_home_raw, ht_away_raw]
        if _is_int(ht_home_raw) and _is_int(ht_away_raw)
        else [None, None]
    )
    match_id = _clean_text(record.get("match_id")) or synthetic_match_id(
        country_slug, date_str, league, home, away
    )
    be_odds = record.get("be_odds")
    if not isinstance(be_odds, Mapping):
        be_odds = {}
    return {
        "country": country_slug,
        "match_id": match_id,
        "date": date_str,
        "league": league,
        "home": home,
        "away": away,
        "ht_home": ht_pair[0],
        "ht_away": ht_pair[1],
        "ft_home": ft_home,
        "ft_away": ft_away,
        "played": played,
        "kickoff_time": _clean_text(record.get("kickoff_time")),
        "odds_home": _odds_value(be_odds.get("home")),
        "odds_draw": _odds_value(be_odds.get("draw")),
        "odds_away": _odds_value(be_odds.get("away")),
    }


def rows_from_payload(
    payload: Any,
    country_slug: str,
    *,
    include_duplicates: bool = False,
    limit: int = 0,
    include_unplayed: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Wiersze do Supabase z envelope ``normalized/v1`` + statystyki odrzuceń."""
    records = payload.get("matches") if isinstance(payload, Mapping) else None
    if not isinstance(records, list):
        raise TypeError("matches_not_a_list")
    rows: list[dict[str, Any]] = []
    duplicates_skipped = 0
    skipped = 0
    unplayed_included = 0
    for record in records:
        if not isinstance(record, Mapping):
            skipped += 1
            continue
        if not include_duplicates and record.get("duplicate"):
            duplicates_skipped += 1
            continue
        row = match_row(record, country_slug, include_unplayed=include_unplayed)
        if row is None:
            skipped += 1
            continue
        rows.append(row)
        if row["ft_home"] is None:
            unplayed_included += 1
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        deduped[(row["country"], row["match_id"])] = row
    deduped_count = len(rows) - len(deduped)
    rows = list(deduped.values())
    if limit and limit > 0 and len(rows) > limit:
        rows = sorted(rows, key=lambda r: r["date"], reverse=True)[:limit]
    stats = {
        "records_in_file": len(records),
        "duplicates_skipped": duplicates_skipped,
        "skipped_unplayed_or_invalid": skipped,
        "duplicate_match_ids_deduped": deduped_count,
        "unplayed_included": unplayed_included,
    }
    return rows, stats


def odds_rows_from_payload(
    payload: Any, country_slug: str, *, include_duplicates: bool = False
) -> list[dict[str, Any]]:
    """Migawki kursów per bukmacher -> wiersze ``public.odds``.

    ``fetched_at`` to czas wygenerowania pliku normalized (brak własnego
    znacznika kursu w źródle). ``is_closing`` zawsze False: kursu zamknięcia
    nie da się odtworzyć z tych danych, więc CLV pozostaje niedostępne.
    """
    if not isinstance(payload, Mapping):
        return []
    fetched_at = _clean_text(payload.get("generated_at"))
    records = payload.get("matches")
    if not isinstance(records, list) or not fetched_at:
        return []
    rows: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        if not include_duplicates and record.get("duplicate"):
            continue
        date_str = _clean_text(record.get("date"))
        if not date_str or not _valid_calendar_date(date_str):
            continue
        match_id = _clean_text(record.get("match_id")) or synthetic_match_id(
            country_slug, date_str, str(record.get("league") or ""),
            str(record.get("home") or ""), str(record.get("away") or ""),
        )
        for entry in record.get("be_odds_by_book") or []:
            if not isinstance(entry, Mapping):
                continue
            book = _clean_text(entry.get("book"))
            home, away = _odds_value(entry.get("home")), _odds_value(entry.get("away"))
            draw = _odds_value(entry.get("draw"))
            if not book or home is None or away is None:
                continue
            rows.append(
                {
                    "country": country_slug,
                    "match_id": match_id,
                    "date": date_str,
                    "book": book,
                    "market": "1x2",
                    "home_odds": home,
                    "draw_odds": draw,
                    "away_odds": away,
                    "fetched_at": fetched_at,
                    "is_closing": False,
                }
            )
    return rows


def _body_excerpt(readable: Any) -> str:
    """Krótki fragment ciała odpowiedzi błędu (tylko do diagnostyki)."""
    try:
        return readable.read().decode("utf-8", "ignore")[:200]
    except Exception:  # noqa: BLE001 — odpowiedź błędu może być niedostępna
        return ""


def duplicates_from_payload(payload: Any) -> list[dict[str, Any]]:
    """Pełne rekordy ``duplicate=true`` z envelope (do oddzielnych plików duplikatów)."""
    records = payload.get("matches") if isinstance(payload, Mapping) else None
    if not isinstance(records, list):
        raise TypeError("matches_not_a_list")
    return [dict(r) for r in records if isinstance(r, Mapping) and r.get("duplicate")]


class SupabaseRestClient:
    """Minimalny klient PostgREST: upsert partii wierszy do ``matches``."""

    def __init__(
        self,
        base_url: str,
        service_key: str,
        *,
        opener: Any = None,
        max_retries: int = 3,
        timeout: int = _REQUEST_TIMEOUT,
        sleep: Any = time.sleep,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._service_key = service_key
        self._opener = opener if opener is not None else urllib.request.urlopen
        self._max_retries = max(1, max_retries)
        self._timeout = timeout
        self._sleep = sleep

    def _build_request(self, rows: Sequence[Mapping[str, Any]]) -> urllib.request.Request:
        body = json.dumps(list(rows), ensure_ascii=False).encode("utf-8")
        return urllib.request.Request(
            f"{self.base_url}/rest/v1/matches?on_conflict=country,match_id",
            data=body,
            headers={
                "apikey": self._service_key,
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
            method="POST",
        )

    def _redact(self, text: str) -> str:
        return text.replace(self._service_key, "***") if self._service_key else text

    def upsert(self, rows: Sequence[Mapping[str, Any]]) -> int:
        """Upsert jednej partii; ponawia błędy 429/5xx/sieci. Zwraca liczbę wierszy."""
        if not rows:
            return 0
        last_error: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            request = self._build_request(rows)
            try:
                with self._opener(request, timeout=self._timeout) as response:
                    status = getattr(response, "status", 200) or 200
                    if status >= 400:
                        raise SupabaseLoadError(
                            self._redact(f"Supabase HTTP {status}: {_body_excerpt(response)}")
                        )
                    return len(rows)
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code != 429 and exc.code < 500:
                    raise SupabaseLoadError(
                        self._redact(f"Supabase HTTP {exc.code}: {_body_excerpt(exc)}")
                    ) from exc
            except SupabaseLoadError:
                raise
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
            if attempt < self._max_retries:
                self._sleep(min(2 ** (attempt - 1), 8))
        raise SupabaseLoadError(
            self._redact(f"Supabase upsert nieudany po {self._max_retries} próbach: {last_error}")
        ) from last_error


def upsert_resilient(
    client: SupabaseRestClient, rows: Sequence[Mapping[str, Any]]
) -> tuple[int, int]:
    """Upsert z bisekcją paczki przy błędzie: pojedynczy wadliwy wiersz
    (np. odrzucany przez Postgrasa) nie gubi całego kraju ani paczki.
    Zwraca (zapisane, pominięte_wadliwe)."""
    if not rows:
        return 0, 0
    try:
        return client.upsert(rows), 0
    except SupabaseLoadError:
        if len(rows) == 1:
            return 0, 1
        mid = len(rows) // 2
        saved_a, bad_a = upsert_resilient(client, rows[:mid])
        saved_b, bad_b = upsert_resilient(client, rows[mid:])
        return saved_a + saved_b, bad_a + bad_b


def run_supabase_load(
    s3_client: Any,
    bucket: str,
    slugs: Sequence[str],
    supabase: SupabaseRestClient | None,
    *,
    include_duplicates: bool = False,
    limit_per_country: int = 0,
    batch_size: int = DEFAULT_BATCH_SIZE,
    dry_run: bool = True,
    write_duplicates: bool = False,
    include_unplayed: bool = False,
) -> dict[str, Any]:
    """Ładunek wybranych krajów; błąd kraju nie zatrzymuje pozostałych."""
    if not dry_run and supabase is None:
        raise TypeError("supabase client wymagany przy zapisie (--write)")
    batch_size = max(1, min(batch_size, MAX_BATCH_SIZE))
    details: list[dict[str, Any]] = []
    failures: list[str] = []
    total_rows = 0
    total_upserted = 0
    total_duplicates_extracted = 0
    total_unplayed_included = 0
    for slug in slugs:
        try:
            payload = get_json(s3_client, bucket, f"{NORMALIZED_PREFIX}{slug}.json")
            rows, stats = rows_from_payload(
                payload,
                slug,
                include_duplicates=include_duplicates,
                limit=limit_per_country,
                include_unplayed=include_unplayed,
            )
            dup_records = duplicates_from_payload(payload)
            duplicates_file = None
            duplicates_extracted = 0
            if write_duplicates and not dry_run:
                duplicates_file = f"{DUPLICATES_PREFIX}{slug}.json"
                put_json(
                    s3_client,
                    bucket,
                    duplicates_file,
                    {
                        "schema_version": 1,
                        "kind": "duplicate_records",
                        "country_slug": slug,
                        "source_key": f"{NORMALIZED_PREFIX}{slug}.json",
                        "count": len(dup_records),
                        "matches": dup_records,
                    },
                )
                duplicates_extracted = len(dup_records)
            upserted = 0
            batches = 0
            skipped_bad = 0
            if not dry_run:
                assert supabase is not None  # sprawdzone powyżej
                for start in range(0, len(rows), batch_size):
                    chunk = rows[start : start + batch_size]
                    saved, bad = upsert_resilient(supabase, chunk)
                    upserted += saved
                    skipped_bad += bad
                    batches += 1
        except Exception as exc:  # noqa: BLE001 — błąd jednego kraju nie zatrzymuje reszty
            failures.append(f"{slug}: {type(exc).__name__}: {exc}")
            continue
        total_rows += len(rows)
        total_upserted += upserted
        total_duplicates_extracted += duplicates_extracted
        total_unplayed_included += stats.get("unplayed_included", 0)
        details.append(
            {
                "country_slug": slug,
                **stats,
                "rows": len(rows),
                "upserted": upserted,
                "skipped_bad_rows": skipped_bad,
                "duplicates_in_file": len(dup_records),
                "duplicates_extracted": duplicates_extracted,
                "duplicates_file": duplicates_file,
                "batches": batches,
            }
        )
    return {
        "ok": not failures,
        "dry_run": dry_run,
        "write_duplicates": write_duplicates,
        "include_unplayed": include_unplayed,
        "supabase_host": urlparse(supabase.base_url).hostname if supabase else None,
        "include_duplicates": include_duplicates,
        "limit_per_country": limit_per_country,
        "batch_size": batch_size,
        "details": details,
        "failures": failures,
        "totals": {
            "countries": len(details),
            "rows": total_rows,
            "upserted": total_upserted,
            "duplicates_extracted": total_duplicates_extracted,
            "unplayed_included": total_unplayed_included,
        },
    }


def format_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Ładowanie meczów do Supabase (normalized/v1 -> public.matches):",
        f"  tryb: {'DRY-RUN (bez zapisu)' if report.get('dry_run') else 'ZAPIS (upsert)'}",
        f"  supabase_host: {report.get('supabase_host')}",
        (
            f"  include_duplicates: {report.get('include_duplicates')}, "
            f"limit_per_country: {report.get('limit_per_country')}, batch_size: {report.get('batch_size')}"
        ),
    ]
    for entry in report.get("details", []):
        lines.append(
            f"  [{entry['country_slug']}] records={entry['records_in_file']} "
            f"duplicates_skipped={entry['duplicates_skipped']} "
            f"skipped={entry['skipped_unplayed_or_invalid']} rows={entry['rows']} "
            f"upserted={entry['upserted']} skipped_bad={entry.get('skipped_bad_rows', 0)} "
            f"batches={entry['batches']} duplicates={entry.get('duplicates_in_file', 0)} "
            f"dup_extracted={entry.get('duplicates_extracted', 0)}"
        )
    for failure in report.get("failures", []):
        lines.append(f"[FAIL] {failure}")
    totals = report.get("totals", {})
    lines.append(
        f"RAZEM: kraje={totals.get('countries')}, rows={totals.get('rows')}, "
        f"upserted={totals.get('upserted')}, w tym nierozegranych={totals.get('unplayed_included')}"
    )
    lines.append(f"OK: {report.get('ok')}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _try_settings(*, use_dotenv: bool = True) -> tuple[Any, list[str]]:
    if use_dotenv:
        load_dotenv()
    try:
        from src.tigris_client import TigrisSettings

        return TigrisSettings.from_env(), []
    except MissingConfigError as exc:
        return None, exc.missing


def _redact(text: str, settings: Any, supabase_key: str) -> str:
    redacted = text
    for secret in (
        getattr(settings, "secret_access_key", ""),
        getattr(settings, "access_key_id", ""),
        supabase_key,
    ):
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="src.supabase_load",
        description="Ładuje mecze z normalized/v1 (Tigris) do Supabase/Postgres (public.matches).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--country",
        action="append",
        dest="countries",
        metavar="SLUG",
        help="Kraj, np. poland. Można powtarzać.",
    )
    group.add_argument("--all-countries", action="store_true", help="Wszystkie kraje z normalized/v1/.")
    parser.add_argument(
        "--include-duplicates",
        action="store_true",
        help="Ładuj też rekordy duplicate=true (domyślnie pomijane; upsert je scali po match_id).",
    )
    parser.add_argument(
        "--include-unplayed",
        action="store_true",
        help="Dodaj też mecze bez wyniku FT (wiersze z FT NULL, played=false; "
        "wymaga migracji schematu z sql/supabase_schema.sql).",
    )
    parser.add_argument(
        "--limit-per-country",
        type=int,
        default=0,
        help="Jeśli >0: ładuj tylko N najnowszych meczów per kraj (test szybkości).",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE, help="Wierszy na żądanie POST.")
    parser.add_argument(
        "--write",
        action="store_true",
        help="Wykonaj prawdziwy zapis (upsert). Bez tej flagi: dry-run (tylko podliczenie).",
    )
    parser.add_argument(
        "--write-duplicates",
        action="store_true",
        help="Zapisz rekordy duplicate=true do oddzielnych plików duplicates/v1/<kraj>.json "
        "w Tigris (tylko z --write; do głównej tabeli nigdy nie trafiają).",
    )
    parser.add_argument("--no-dotenv", action="store_true", help="Nie wczytuj pliku .env.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Wypisz raport jako JSON.")
    parser.add_argument("--report-out", metavar="FILE", help="Zapisz raport JSON dodatkowo do pliku.")
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error("--batch-size musi być >= 1")
    if args.limit_per_country < 0:
        parser.error("--limit-per-country musi być >= 0")

    settings, missing = _try_settings(use_dotenv=not args.no_dotenv)
    if settings is None:
        print(format_config_report(missing), file=sys.stderr)
        return 2
    try:
        supabase_url, supabase_key = get_supabase_settings()
    except SupabaseConfigError as exc:
        print(
            "FAIL — brak konfiguracji Supabase: "
            + ", ".join(exc.missing)
            + "\nUstaw je lokalnie w .env albo w GitHub Secrets "
            "(Settings -> Secrets and variables -> Actions): "
            "SUPABASE_URL=https://<projekt>.supabase.co oraz SUPABASE_SERVICE_KEY "
            "(klucz service_role z Supabase: Settings -> API). Klucza nigdy nie wypisujemy.",
            file=sys.stderr,
        )
        return 2

    try:
        client = build_s3_client(settings)
    except RuntimeError as exc:
        print(f"FAIL — {_redact(str(exc), settings, supabase_key)}", file=sys.stderr)
        return 1

    supabase = SupabaseRestClient(supabase_url, supabase_key)
    try:
        slugs = (
            derive_country_slugs(client, settings.bucket)
            if args.all_countries
            else [c.strip() for c in (args.countries or []) if c.strip()]
        )
        report = run_supabase_load(
            client,
            settings.bucket,
            slugs,
            supabase,
            include_duplicates=args.include_duplicates,
            limit_per_country=args.limit_per_country,
            batch_size=args.batch_size,
            dry_run=not args.write,
            write_duplicates=args.write_duplicates,
            include_unplayed=args.include_unplayed,
        )
    except Exception as exc:  # noqa: BLE001 — czysta diagnostyka CLI, bez sekretów
        print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings, supabase_key)}", file=sys.stderr)
        return 1

    if args.report_out:
        Path(args.report_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report_out).write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_text(report))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
