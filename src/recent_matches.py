"""Snapshot ostatnich meczów per kraj z normalized/v1 (do tabeli na stronie).

Czyta wyłącznie pliki ``normalized/v1/<kraj>.json`` (tylko odczyt) i eksportuje
kompaktowy snapshot: dla każdego kraju ostatnie ``--per-country`` rozegrane
mecze (sortowanie po dacie malejąco; domyślnie bez kopii ``duplicate=true``).
Wynik to mały JSON z wierszami ``[data, liga, gospodarz, gość, ht_home,
ht_away, ft_home, ft_away]``, który CI publikuje do brancha
``reports/matches-<run_id>``, a strona osadza jako dane tabeli.
Pełne archiwum JSON pozostaje wyłącznie w Tigris Storage — snapshot niesie
tylko wiersze wynikowe potrzebne do wyświetlenia.

Przykłady::

    python -m src.recent_matches --all-countries --per-country 10 --json --report-out recent.json
    python -m src.recent_matches --country poland --country cyprus --per-country 5

Kody wyjścia: 0 = OK, 1 = błąd pobrania kraju, 2 = brak konfiguracji.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.tigris_client import (
    MissingConfigError,
    build_s3_client,
    format_config_report,
    get_json,
    list_object_infos,
    load_dotenv,
)

NORMALIZED_PREFIX = "normalized/v1/"
SNAPSHOT_VERSION = "v1"
DEFAULT_PER_COUNTRY = 10
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _clean_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def compact_row(record: Mapping[str, Any]) -> list[Any] | None:
    """Rekord kanoniczny -> zwarty wiersz tabeli albo None, gdy mecz się nie kwalifikuje."""
    ft_home, ft_away = record.get("ft_home"), record.get("ft_away")
    if not (_is_int(ft_home) and _is_int(ft_away)):
        return None
    date = _clean_str(record.get("match_date"))
    if date is None or not _DATE_RE.match(date):
        return None
    home = _clean_str(record.get("home_team"))
    away = _clean_str(record.get("away_team"))
    if home is None or away is None:
        return None
    ht_home, ht_away = record.get("ht_home"), record.get("ht_away")
    ht_pair = [ht_home, ht_away] if _is_int(ht_home) and _is_int(ht_away) else [None, None]
    league = _clean_str(record.get("league")) or "?"
    return [date, league, home, away, ht_pair[0], ht_pair[1], ft_home, ft_away]


def recent_rows(
    records: Sequence[Mapping[str, Any]],
    *,
    per_country: int = DEFAULT_PER_COUNTRY,
    include_duplicates: bool = False,
) -> list[list[Any]]:
    """Ostatnie ``per_country`` rozegranych meczów (data malejąco, stabilny tie-break)."""
    candidates = []
    for record in records:
        if not include_duplicates and record.get("duplicate"):
            continue
        row = compact_row(record)
        if row is None:
            continue
        tie_break = (
            str(record.get("match_date") or ""),
            str(record.get("kickoff_time") or ""),
            str(record.get("match_id") or ""),
            str(record.get("home_team") or ""),
            str(record.get("away_team") or ""),
        )
        candidates.append((tie_break, row))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in candidates[:per_country]]


def snapshot_from_payload(
    payload: Any,
    *,
    country_slug: str,
    per_country: int = DEFAULT_PER_COUNTRY,
    include_duplicates: bool = False,
) -> dict[str, Any]:
    """Snapshot jednego kraju z envelopu normalized/v1."""
    if not isinstance(payload, Mapping):
        raise TypeError("payload_not_an_object")
    raw_matches = payload.get("matches")
    if not isinstance(raw_matches, list):
        raise TypeError("matches_not_a_list")
    records = [r for r in raw_matches if isinstance(r, Mapping)]
    rows = recent_rows(
        records, per_country=per_country, include_duplicates=include_duplicates
    )
    return {
        "country_slug": country_slug,
        "source_key": payload.get("source_key"),
        "records_in_file": len(raw_matches),
        "matches": rows,
    }


def derive_country_slugs(client: Any, bucket: str) -> list[str]:
    infos = list_object_infos(client, bucket, NORMALIZED_PREFIX)
    slugs: list[str] = []
    for info in infos:
        key = str(info.get("key", ""))
        match = re.match(r"^normalized/v1/([a-z0-9][a-z0-9-]*)\.json$", key)
        if match:
            slugs.append(match.group(1))
    return sorted(slugs)


def run_recent_matches(
    client: Any,
    bucket: str,
    slugs: Sequence[str],
    *,
    per_country: int = DEFAULT_PER_COUNTRY,
    include_duplicates: bool = False,
) -> dict[str, Any]:
    """Snapshot ostatnich meczów dla listy krajów; błąd kraju nie zatrzymuje reszty."""
    countries: dict[str, list[list[Any]]] = {}
    details: list[dict[str, Any]] = []
    failures: list[str] = []
    for slug in slugs:
        try:
            payload = get_json(client, bucket, f"{NORMALIZED_PREFIX}{slug}.json")
            snapshot = snapshot_from_payload(
                payload,
                country_slug=slug,
                per_country=per_country,
                include_duplicates=include_duplicates,
            )
        except Exception as exc:  # noqa: BLE001 — błąd jednego kraju nie zatrzymuje pozostałych
            failures.append(f"{slug}: {type(exc).__name__}: {exc}")
            continue
        countries[slug] = snapshot["matches"]
        details.append(
            {
                "country_slug": slug,
                "source_key": snapshot["source_key"],
                "records_in_file": snapshot["records_in_file"],
                "matches_n": len(snapshot["matches"]),
                "latest_date": snapshot["matches"][0][0] if snapshot["matches"] else None,
            }
        )
    return {
        "ok": not failures,
        "bucket": bucket,
        "normalized_prefix": NORMALIZED_PREFIX,
        "snapshot_version": SNAPSHOT_VERSION,
        "per_country": per_country,
        "include_duplicates": include_duplicates,
        "countries": countries,
        "details": details,
        "failures": failures,
    }


def format_recent_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Ostatnie mecze DAWID (normalized/v1 snapshot):",
        f"  bucket: {report.get('bucket')}",
        f"  per_country: {report.get('per_country')}, include_duplicates: {report.get('include_duplicates')}",
    ]
    countries = report.get("countries", {})
    for slug in sorted(countries):
        rows = countries[slug]
        lines.append(f"  [{slug}] matches={len(rows)}")
        for row in rows:
            ht = "-" if row[4] is None else f"{row[4]}-{row[5]}"
            lines.append(
                f"    {row[0]} | {row[1]} | {row[2]} - {row[3]} | HT {ht} | FT {row[6]}-{row[7]}"
            )
    for failure in report.get("failures", []):
        lines.append(f"[FAIL] {failure}")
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


def _redact(text: str, settings: Any) -> str:
    redacted = text
    for secret in (getattr(settings, "secret_access_key", ""), getattr(settings, "access_key_id", "")):
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="src.recent_matches",
        description="Snapshot ostatnich meczów per kraj z normalized/v1 (tabela na stronie; tylko odczyt).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--country", action="append", dest="countries", metavar="SLUG", help="Kraj, np. poland. Można powtarzać.")
    group.add_argument("--all-countries", action="store_true", help="Wszystkie kraje z normalized/v1/.")
    parser.add_argument("--per-country", type=int, default=DEFAULT_PER_COUNTRY, help="Ile ostatnich meczów brać per kraj.")
    parser.add_argument("--include-duplicates", action="store_true", help="Licz też rekordy duplicate=true (domyślnie pomijane).")
    parser.add_argument("--no-dotenv", action="store_true", help="Nie wczytuj pliku .env.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Wypisz snapshot jako JSON.")
    parser.add_argument("--report-out", metavar="FILE", help="Zapisz ten sam raport dodatkowo do pliku (np. do publikacji w repo).")
    args = parser.parse_args(argv)

    settings, missing = _try_settings(use_dotenv=not args.no_dotenv)
    if settings is None:
        print(format_config_report(missing), file=sys.stderr)
        return 2
    try:
        client = build_s3_client(settings)
    except RuntimeError as exc:
        print(f"FAIL — {_redact(str(exc), settings)}", file=sys.stderr)
        return 1

    try:
        slugs = (
            derive_country_slugs(client, settings.bucket)
            if args.all_countries
            else [c.strip() for c in (args.countries or []) if c.strip()]
        )
        report = run_recent_matches(
            client,
            settings.bucket,
            slugs,
            per_country=args.per_country,
            include_duplicates=bool(args.include_duplicates),
        )
    except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zamiast stack trace
        print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
        return 1

    if report.get("failures"):
        report = {**report, "failures": [_redact(f, settings) for f in report["failures"]]}

    if args.json_output:
        output_text = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        output_text = format_recent_text(report)
    print(output_text)
    if args.report_out:
        try:
            out_path = Path(args.report_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(output_text + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zapisu raportu
            print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
            return 1
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
