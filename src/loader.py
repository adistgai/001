"""Loader/normalizator archiwum meczów DAWID (źródło -> normalized/v1).

Zasady (patrz .claude/skills/tigris-match-archive/SKILL.md):
- Źródło jest tylko do odczytu: ``mecze/<kraj>.json`` + ``mecze/_provenance.json``.
  Loader nigdy nie nadpisuje ani nie usuwa obiektów źródłowych.
- Wyjście (tylko z jawnym ``--write``): ``normalized/v1/<kraj>.json`` —
  jeden plik per kraj, kanoniczne rekordy + proweniencja (plik źródłowy,
  `generated_at`, hash SHA-256 źródła, wpis manifestu, wersja loadera).
- Domyślnie ``--dry-run``: pełna walidacja i raport QC bez zapisu do Tigris.
- Każdy rekord wnosi wyłącznie dane ze swojego wpisu źródłowego
  (wynik FT/HT, strzelcy z `goals`, kursy `odds_/be_/op_/by_book`, kontekst meczu).
  Pełna lista strzelców jest oznaczana flagą kompletności względem FT
  (`exact`/`partial`/`missing`/`unplayed`) — FT pozostaje wynikiem autorytatywnym.
- Duplikaty `match_id` (ten sam `source:source_match_id`) są zachowywane
  i oznaczane (`duplicate`, `duplicate_index`, `duplicate_group_size`) — nie odrzucamy ich;
  odrzucane są tylko rekordy niespełniające QC schematu/wyników.

Przykłady::

    python -m src.loader --country poland --dry-run
    python -m src.loader --country poland --country england --country cyprus --dry-run
    python -m src.loader --all-countries --dry-run
    python -m src.loader --country poland --write        # dopiero po akceptacji dry-run

Kody wyjścia: 0 = OK, 1 = błędy QC/pobrania, 2 = brak konfiguracji.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.tigris_client import (
    MissingConfigError,
    build_s3_client,
    format_config_report,
    get_object_bytes,
    head_object_info,
    list_object_infos,
    load_dotenv,
    put_json,
)

LOADER_VERSION = "v1"
SCHEMA_VERSION = 1
SOURCE_PREFIX = "mecze/"
OUTPUT_PREFIX = "normalized/v1/"
DEFAULT_MANIFEST_KEY = "mecze/_provenance.json"
RESERVED_SLUGS = {"manifest", "index", "meta", "_index", "coverage"}
MINUTE_RE = re.compile(r"^(\d+)(?:\+(\d+))?$")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _clean_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _valid_score(record: Mapping[str, Any], field: str, errors: list[str]) -> int | None:
    value = record.get(field)
    if value is None:
        return None
    if _is_int(value) and value >= 0:
        return value
    errors.append(f"invalid_score:{field}={value!r}")
    return None


def _valid_odds_value(value: Any, warnings: list[str], label: str) -> float | int | None:
    if value is None:
        return None
    if _is_number(value) and value > 1:
        return value
    warnings.append(f"invalid_odds:{label}={value!r}")
    return None


def _valid_books(value: Any, warnings: list[str], label: str) -> int | None:
    if value is None:
        return None
    if _is_int(value) and value >= 0:
        return value
    warnings.append(f"invalid_books:{label}={value!r}")
    return None


def _odds_group(
    record: Mapping[str, Any], prefix: str, warnings: list[str]
) -> dict[str, Any]:
    home_field = f"{prefix}_home" if prefix else "odds_home"
    draw_field = f"{prefix}_draw" if prefix else "odds_draw"
    away_field = f"{prefix}_away" if prefix else "odds_away"
    books_field = f"{prefix}_books" if prefix else "odds_books"
    return {
        "home": _valid_odds_value(record.get(home_field), warnings, home_field),
        "draw": _valid_odds_value(record.get(draw_field), warnings, draw_field),
        "away": _valid_odds_value(record.get(away_field), warnings, away_field),
        "books": _valid_books(record.get(books_field), warnings, books_field),
    }


def _normalize_goals(
    record: Mapping[str, Any], warnings: list[str]
) -> list[dict[str, Any]]:
    raw_goals = record.get("goals")
    if raw_goals is None:
        return []
    if not isinstance(raw_goals, list):
        warnings.append("goals_not_a_list")
        return []
    home_team = _clean_str(record.get("home_team"))
    away_team = _clean_str(record.get("away_team"))
    normalized: list[dict[str, Any]] = []
    for index, goal in enumerate(raw_goals):
        if not isinstance(goal, Mapping):
            warnings.append(f"goal_not_an_object:{index}")
            continue
        player = _clean_str(goal.get("player"))
        if player is None:
            warnings.append(f"goal_missing_player:{index}")
        minute_raw = goal.get("minute")
        minute_text = str(minute_raw) if minute_raw is not None else None
        minute_base: int | None = None
        stoppage: int | None = None
        minute_match = MINUTE_RE.match(minute_text or "")
        if minute_match:
            minute_base = int(minute_match.group(1))
            stoppage = int(minute_match.group(2)) if minute_match.group(2) else None
        elif minute_text is not None:
            warnings.append(f"goal_bad_minute:{index}={minute_text!r}")
        team_raw = goal.get("team")
        side: str | None = None
        team_name: str | None = None
        if team_raw == "home":
            side, team_name = "home", home_team
        elif team_raw == "away":
            side, team_name = "away", away_team
        elif isinstance(team_raw, str) and team_raw in (home_team, away_team):
            side = "home" if team_raw == home_team else "away"
            team_name = team_raw
        elif team_raw is not None:
            warnings.append(f"goal_unknown_team:{index}={team_raw!r}")
            team_name = str(team_raw)
        penalty = goal.get("penalty")
        own_goal = goal.get("own_goal")
        if not isinstance(penalty, bool):
            warnings.append(f"goal_bad_penalty:{index}")
            penalty = bool(penalty)
        if not isinstance(own_goal, bool):
            warnings.append(f"goal_bad_own_goal:{index}")
            own_goal = bool(own_goal)
        normalized.append(
            {
                "player": player,
                "minute_raw": minute_text,
                "minute_base": minute_base,
                "stoppage": stoppage,
                "side": side,
                "team": team_name,
                "penalty": penalty,
                "own_goal": own_goal,
            }
        )
    return normalized


def _normalize_by_book(record: Mapping[str, Any], warnings: list[str]) -> list[dict[str, Any]]:
    raw_entries = record.get("be_odds_by_book")
    if raw_entries is None:
        return []
    if not isinstance(raw_entries, list):
        warnings.append("be_odds_by_book_not_a_list")
        return []
    entries: list[dict[str, Any]] = []
    for index, entry in enumerate(raw_entries):
        if not isinstance(entry, Mapping):
            warnings.append(f"by_book_entry_not_an_object:{index}")
            continue
        book = _clean_str(entry.get("book"))
        if book is None:
            warnings.append(f"by_book_missing_name:{index}")
        entries.append(
            {
                "book": book,
                "home": _valid_odds_value(entry.get("home"), warnings, f"by_book:{index}:home"),
                "draw": _valid_odds_value(entry.get("draw"), warnings, f"by_book:{index}:draw"),
                "away": _valid_odds_value(entry.get("away"), warnings, f"by_book:{index}:away"),
            }
        )
    return entries


def _result_1x2(home: int | None, away: int | None) -> str | None:
    if home is None or away is None:
        return None
    if home > away:
        return "1"
    if home < away:
        return "2"
    return "X"


def canonicalize_record(
    record: Any,
    *,
    country_slug: str,
    source_key: str,
    file_generated_at: Any = None,
    manifest_entry: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, list[str], list[str]]:
    """Jeden rekord źródłowy -> rekord kanoniczny. Zwraca (rekord|None, błędy, ostrzeżenia)."""
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(record, Mapping):
        return None, ["record_not_an_object"], warnings

    home_team = _clean_str(record.get("home_team"))
    away_team = _clean_str(record.get("away_team"))
    if home_team is None:
        errors.append("missing_home_team")
    if away_team is None:
        errors.append("missing_away_team")

    match_date_raw = _clean_str(record.get("match_date"))
    match_date: str | None = None
    if match_date_raw and DATE_RE.match(match_date_raw):
        match_date = DATE_RE.match(match_date_raw).group(1)  # type: ignore[union-attr]
    else:
        errors.append(f"invalid_match_date={match_date_raw!r}")

    source = _clean_str(record.get("source"))
    source_match_id = _clean_str(record.get("source_match_id"))
    if source_match_id is None:
        errors.append("missing_source_match_id")
    if source is None:
        warnings.append("missing_source")

    ht_home = _valid_score(record, "ht_home", errors)
    ht_away = _valid_score(record, "ht_away", errors)
    ft_home = _valid_score(record, "ft_home", errors)
    ft_away = _valid_score(record, "ft_away", errors)
    ht_present = ht_home is not None and ht_away is not None
    ft_present = ft_home is not None and ft_away is not None
    if (ht_home is None) != (ht_away is None):
        errors.append("ht_score_pair_incomplete")
    if (ft_home is None) != (ft_away is None):
        errors.append("ft_score_pair_incomplete")
    if ht_present and ft_present and (ht_home > ft_home or ht_away > ft_away):  # type: ignore[operator]
        errors.append("ht_greater_than_ft")

    for optional in ("country", "league", "stage"):
        if _clean_str(record.get(optional)) is None:
            warnings.append(f"missing_{optional}")

    if errors:
        return None, errors, warnings

    goals = _normalize_goals(record, warnings)
    played = ft_present
    if not played:
        scorer_completeness = "unplayed"
        missing_goals = None
    else:
        ft_total = ft_home + ft_away  # type: ignore[operator]
        missing_goals = ft_total - len(goals)
        if missing_goals == 0:
            scorer_completeness = "exact"
        elif missing_goals > 0 and goals:
            scorer_completeness = "partial"
        elif missing_goals > 0:
            scorer_completeness = "missing"
        else:
            scorer_completeness = "overfull"
            warnings.append("goals_more_than_ft")

    by_book = _normalize_by_book(record, warnings)
    match_id = f"{source}:{source_match_id}" if source else str(source_match_id)

    canonical: dict[str, Any] = {
        "match_id": match_id,
        "source_match_id": source_match_id,
        "source": source,
        "country_slug": country_slug,
        "country": _clean_str(record.get("country")),
        "league": _clean_str(record.get("league")),
        "stage": _clean_str(record.get("stage")),
        "match_date": match_date,
        "kickoff_time": _clean_str(record.get("kickoff_time")),
        "home_team": home_team,
        "away_team": away_team,
        "ht_home": ht_home,
        "ht_away": ht_away,
        "ft_home": ft_home,
        "ft_away": ft_away,
        "played": played,
        "result_ht": _result_1x2(ht_home, ht_away),
        "result_ft": _result_1x2(ft_home, ft_away),
        "total_goals_ft": (ft_home + ft_away) if played else None,
        "goal_diff_ft": (ft_home - ft_away) if played else None,  # type: ignore[operator]
        "second_half_home": (ft_home - ht_home) if (played and ht_present) else None,  # type: ignore[operator]
        "second_half_away": (ft_away - ht_away) if (played and ht_present) else None,  # type: ignore[operator]
        "btts_ft": bool(played and ft_home and ft_away),
        "btts_ht": bool(ht_present and ht_home and ht_away),
        "clean_sheet_home": (ft_away == 0) if played else None,
        "clean_sheet_away": (ft_home == 0) if played else None,
        "goals": goals,
        # Domyślnie brak duplikatu; load_country_payload oznacza grupy po całym pliku.
        "duplicate": False,
        "duplicate_index": 0,
        "duplicate_group_size": 1,
        "scorers_completeness": scorer_completeness,
        "missing_goals_vs_ft": missing_goals,
        "first_goal": goals[0] if goals else None,
        "last_goal": goals[-1] if goals else None,
        "odds": _odds_group(record, "odds", warnings),
        "be_odds": _odds_group(record, "be_odds", warnings),
        "op_odds": _odds_group(record, "op_odds", warnings),
        "be_odds_by_book": by_book,
        "match_url": _clean_str(record.get("match_url")),
        "provenance": {
            "source_key": source_key,
            "file_generated_at": file_generated_at,
            "manifest": dict(manifest_entry) if manifest_entry else None,
        },
    }
    return canonical, errors, warnings


def _short_reason(reason: str) -> str:
    return reason.split("=")[0].split(":")[0] if reason else reason


def load_country_payload(
    raw_bytes: bytes, *, country_slug: str, source_key: str, manifest_entry: Mapping[str, Any] | None
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parsuj plik źródłowy i kanonizuj rekordy. Zwraca (payload wynikowy, raport kraju)."""
    payload = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(payload, Mapping):
        raise TypeError("top_level_not_an_object")
    matches = payload.get("matches")
    if not isinstance(matches, list):
        raise TypeError("matches_not_a_list")

    generated_at = payload.get("generated_at")
    canonical_records: list[dict[str, Any]] = []
    rejection_reasons: Counter[str] = Counter()
    warning_reasons: Counter[str] = Counter()
    completeness: Counter[str] = Counter()
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []
    rejected = 0

    for record in matches:
        canonical, errors, warnings = canonicalize_record(
            record,
            country_slug=country_slug,
            source_key=source_key,
            file_generated_at=generated_at,
            manifest_entry=manifest_entry,
        )
        for warning in warnings:
            warning_reasons[_short_reason(warning)] += 1
        if canonical is None:
            rejected += 1
            for error in errors:
                rejection_reasons[_short_reason(error)] += 1
            continue
        match_id = canonical["match_id"]
        if match_id in seen_ids and match_id not in duplicate_ids and len(duplicate_ids) < 20:
            duplicate_ids.append(match_id)
        seen_ids.add(match_id)
        completeness[str(canonical["scorers_completeness"])] += 1
        canonical_records.append(canonical)

    # Duplikaty zostają zachowane (decyzja użytkownika z 2027-01-01): oznaczamy je
    # zamiast odrzucać. Pierwszy rekord grupy: duplicate=False; kolejne kopie: True.
    group_counts = Counter(rec["match_id"] for rec in canonical_records)
    seen_counts: Counter[str] = Counter()
    for rec in canonical_records:
        idx = seen_counts[rec["match_id"]]
        seen_counts[rec["match_id"]] += 1
        rec["duplicate"] = idx > 0
        rec["duplicate_index"] = idx
        rec["duplicate_group_size"] = group_counts[rec["match_id"]]
    duplicate_groups = sum(1 for size in group_counts.values() if size > 1)
    duplicate_extra = sum(size - 1 for size in group_counts.values() if size > 1)

    count_field = payload.get("count")
    envelope: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "country_slug": country_slug,
        "source_key": source_key,
        "source_generated_at": generated_at,
        "source_demo": payload.get("demo"),
        "source_sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "manifest_entry": dict(manifest_entry) if manifest_entry else None,
        "loader": {"name": "dawid-loader", "version": LOADER_VERSION},
        "count": len(canonical_records),
        "matches": canonical_records,
    }
    report = {
        "country_slug": country_slug,
        "source_key": source_key,
        "source_count_field": count_field,
        "count_field_matches": (count_field == len(matches)) if _is_int(count_field) else None,
        "records_total": len(matches),
        "accepted": len(canonical_records),
        "rejected": rejected,
        "rejection_reasons": dict(sorted(rejection_reasons.items())),
        "warning_reasons": dict(sorted(warning_reasons.items())),
        "scorers_completeness": dict(sorted(completeness.items())),
        "duplicate_groups": duplicate_groups,
        "duplicate_extra_records": duplicate_extra,
        "duplicate_marked_records": duplicate_extra,
        "duplicate_match_ids_sample": duplicate_ids,
        "output_key": f"{OUTPUT_PREFIX}{country_slug}.json",
    }
    return envelope, report


def derive_country_slugs(client: Any, bucket: str, prefix: str = SOURCE_PREFIX) -> list[str]:
    infos = list_object_infos(client, bucket, prefix)
    slugs: list[str] = []
    for info in infos:
        key = str(info.get("key", ""))
        match = re.match(r"^mecze/([a-z0-9][a-z0-9-]*)\.json$", key)
        if match and match.group(1) not in RESERVED_SLUGS:
            slugs.append(match.group(1))
    return sorted(slugs)


def run_loader(
    client: Any,
    bucket: str,
    slugs: Sequence[str],
    *,
    write: bool = False,
    manifest_key: str = DEFAULT_MANIFEST_KEY,
) -> dict[str, Any]:
    manifest: Mapping[str, Any] = {}
    manifest_error: str | None = None
    try:
        loaded_manifest = json.loads(get_object_bytes(client, bucket, manifest_key).decode("utf-8"))
        if isinstance(loaded_manifest, Mapping):
            manifest = loaded_manifest
        else:
            manifest_error = "manifest_not_an_object"
    except Exception as exc:  # noqa: BLE001 — manifest jest opcjonalny, raportujemy i jedziemy dalej
        manifest_error = f"{type(exc).__name__}: {exc}"

    country_reports: list[dict[str, Any]] = []
    failures: list[str] = []
    for slug in slugs:
        source_key = f"{SOURCE_PREFIX}{slug}.json"
        try:
            head_info = head_object_info(client, bucket, source_key) if hasattr(client, "head_object") else None
        except Exception:  # noqa: BLE001 — metadane są tylko dodatkiem do raportu
            head_info = None
        entry = manifest.get(slug) if isinstance(manifest, Mapping) else None
        manifest_entry = entry if isinstance(entry, Mapping) else None
        try:
            raw_bytes = get_object_bytes(client, bucket, source_key)
            envelope, report = load_country_payload(
                raw_bytes, country_slug=slug, source_key=source_key, manifest_entry=manifest_entry
            )
        except Exception as exc:  # noqa: BLE001 — błąd jednego kraju nie zatrzymuje pozostałych
            failures.append(f"{slug}: {type(exc).__name__}: {exc}")
            country_reports.append(
                {
                    "country_slug": slug,
                    "source_key": source_key,
                    "head": head_info,
                    "failed": True,
                }
            )
            continue
        report["head"] = head_info
        report["written"] = False
        if write and report["rejected"] == 0:
            put_json(client, bucket, report["output_key"], envelope)
            report["written"] = True
        elif write and report["rejected"] > 0:
            report["write_skipped_reason"] = "rejected_records_present"
        country_reports.append(report)

    ok = not failures and all(r.get("rejected", 0) == 0 for r in country_reports if not r.get("failed"))
    return {
        "ok": ok,
        "dry_run": not write,
        "bucket": bucket,
        "manifest_key": manifest_key,
        "manifest_error": manifest_error,
        "loader_version": LOADER_VERSION,
        "schema_version": SCHEMA_VERSION,
        "countries": country_reports,
        "failures": failures,
    }


def format_loader_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Loader DAWID:",
        f"  bucket: {report.get('bucket')}",
        f"  dry_run: {report.get('dry_run')}",
    ]
    if report.get("manifest_error"):
        lines.append(f"  manifest_error: {report['manifest_error']}")
    for country in report.get("countries", []):
        slug = country.get("country_slug")
        if country.get("failed"):
            lines.append(f"  [{slug}] FAIL — zobacz failures poniżej")
            continue
        lines.append(
            f"  [{slug}] total={country['records_total']}, accepted={country['accepted']}, "
            f"rejected={country['rejected']}, count_matches={country['count_field_matches']}, "
            f"written={country.get('written', False)}"
        )
        lines.append(f"    scorers_completeness: {country['scorers_completeness']}")
        if country.get("duplicate_extra_records"):
            lines.append(
                f"    duplicates: groups={country.get('duplicate_groups')}, "
                f"extra_records={country['duplicate_extra_records']} (marked, kept)"
            )
        if country["rejection_reasons"]:
            lines.append(f"    rejection_reasons: {country['rejection_reasons']}")
        if country["warning_reasons"]:
            lines.append(f"    warning_reasons: {country['warning_reasons']}")
        if country.get("write_skipped_reason"):
            lines.append(f"    write_skipped_reason: {country['write_skipped_reason']}")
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
        prog="src.loader",
        description="Loader/normalizator mecze/<kraj>.json -> normalized/v1/<kraj>.json (domyślnie dry-run).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--country", action="append", dest="countries", metavar="SLUG", help="Kraj do załadowania, np. poland. Można powtarzać.")
    group.add_argument("--all-countries", action="store_true", help="Wszystkie kraje z prefiks mecze/ (poza _provenance/manifestami).")
    write_group = parser.add_mutually_exclusive_group()
    write_group.add_argument("--dry-run", action="store_true", help="Tylko waliduj i raportuj (domyślne).")
    write_group.add_argument("--write", action="store_true", help="Zapisz normalized/v1/<kraj>.json dla krajów bez odrzuceń.")
    parser.add_argument("--manifest-key", default=DEFAULT_MANIFEST_KEY, help="Klucz manifestu proweniencji.")
    parser.add_argument("--no-dotenv", action="store_true", help="Nie wczytuj pliku .env.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Wypisz raport jako JSON.")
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
        if args.all_countries:
            slugs = derive_country_slugs(client, settings.bucket)
        else:
            slugs = [c.strip() for c in (args.countries or []) if c.strip()]
        report = run_loader(
            client,
            settings.bucket,
            slugs,
            write=bool(args.write),
            manifest_key=args.manifest_key,
        )
    except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zamiast stack trace
        print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
        return 1

    # Redakcja sekretów w ewentualnych komunikatach błędów krajów.
    if report.get("failures"):
        report = dict(report)
        report["failures"] = [_redact(f, settings) for f in report["failures"]]

    if args.json_output:
        output_text = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        output_text = format_loader_text(report)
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
