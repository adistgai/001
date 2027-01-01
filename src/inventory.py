"""Inwentaryzacja bucketa i sonda schematu plików archiwum DAWID.

Dwa tryby (tylko odczyt; niczego nie zapisują w Tigris):

- ``--list``: pełna lista obiektów pod prefiksem (domyślnie ``mecze/``)
  z metadanymi z samego listowania — bez pobierania treści (bucket ma > 1 GB).
  Raport grupuje obiekty wg pierwszego segmentu klucza i rozszerzenia,
  wyciąga slug-i krajów z kluczy ``mecze/<kraj>.json`` i pokazuje największe pliki.
- ``--probe-key <klucz>`` (można powtarzać): pobiera wskazany plik JSON
  (np. ``mecze/poland.json``) i wypisuje sondę schematu: klucze najwyższego
  poziomu, proweniencję (``generated_at``/``demo``/``count``), liczbę rekordów
  w ``matches``, pola rekordów z typami JSON, podklucze pól zagnieżdżonych,
  zakresy pól datopodobnych oraz niskokardynalne wartości kategoryczne
  (np. ligi/sezon/status). Do logów trafiają tylko nazwy pól, typy,
  liczności i krótkie wartości kategoryczne — nie całe rekordy meczów.

Przykłady::

    python -m src.inventory --list --prefix mecze/
    python -m src.inventory --probe-key mecze/poland.json
    python -m src.inventory --probe-key mecze/poland.json --probe-key mecze/england.json --json

Kody wyjścia: 0 = OK, 1 = błąd pobrania/sondy, 2 = brak konfiguracji.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.tigris_client import (
    MissingConfigError,
    build_s3_client,
    format_config_report,
    get_json,
    head_object_info,
    list_object_infos,
    load_dotenv,
)

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?)?")
COUNTRY_KEY_RE = re.compile(r"^mecze/([a-z0-9][a-z0-9-]*)\.json$")
# Klucze mecze/<nazwa>.json, które nie są plikami krajów (indeksy/manifesty).
RESERVED_SLUGS = {"manifest", "index", "meta", "_index", "coverage"}
PROVENANCE_KEYS = ("generated_at", "demo", "count", "source", "origin", "date", "note", "version", "schema_version")
MAX_PROBE_RECORDS = 10_000
MAX_DISTINCT = 20
MAX_TEXT_VALUE = 80


def json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _short_value(value: Any) -> Any:
    """Wartość skalarną do raportu skracamy, żeby logi nie puchły."""
    if isinstance(value, str) and len(value) > MAX_TEXT_VALUE:
        return value[: MAX_TEXT_VALUE - 3] + "..."
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    if isinstance(value, str):
        return value
    return {"type": json_type(value), "len": len(value) if isinstance(value, (list, dict)) else None}


# ---------------------------------------------------------------------------
# Inwentaryzacja (samo listowanie, bez pobierania treści)
# ---------------------------------------------------------------------------


def inventory_report(objects: Sequence[Mapping[str, Any]], *, bucket: str, prefix: str) -> dict[str, Any]:
    total_size = sum(int(o.get("size", 0) or 0) for o in objects)
    by_top_prefix: dict[str, dict[str, int]] = defaultdict(lambda: {"count": 0, "size": 0})
    by_extension: dict[str, dict[str, int]] = defaultdict(lambda: {"count": 0, "size": 0})
    country_slugs: list[str] = []
    other_keys: list[str] = []
    modified_values = [o["last_modified"] for o in objects if o.get("last_modified")]

    for obj in objects:
        key = str(obj.get("key", ""))
        size = int(obj.get("size", 0) or 0)
        top = key.split("/", 1)[0] if "/" in key else "(root)"
        by_top_prefix[top]["count"] += 1
        by_top_prefix[top]["size"] += size
        basename = key.rsplit("/", 1)[-1]
        extension = ("." + basename.rsplit(".", 1)[-1].lower()) if "." in basename else "(none)"
        by_extension[extension]["count"] += 1
        by_extension[extension]["size"] += size
        match = COUNTRY_KEY_RE.match(key)
        if match and match.group(1) not in RESERVED_SLUGS:
            country_slugs.append(match.group(1))
        else:
            other_keys.append(key)

    largest = sorted(objects, key=lambda o: int(o.get("size", 0) or 0), reverse=True)[:10]
    return {
        "bucket": bucket,
        "prefix": prefix,
        "total_objects": len(objects),
        "total_size_bytes": total_size,
        "total_size_mb": round(total_size / (1024 * 1024), 2),
        "last_modified_min": min(modified_values) if modified_values else None,
        "last_modified_max": max(modified_values) if modified_values else None,
        "by_top_prefix": dict(sorted(by_top_prefix.items())),
        "by_extension": dict(sorted(by_extension.items())),
        "country_slugs": sorted(country_slugs),
        "country_count": len(country_slugs),
        "other_keys": sorted(other_keys),
        "largest_objects": [
            {"key": o.get("key"), "size": int(o.get("size", 0) or 0), "last_modified": o.get("last_modified")}
            for o in largest
        ],
        "objects": [dict(o) for o in objects],
    }


def format_inventory_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Inwentaryzacja Tigris:",
        f"  bucket: {report['bucket']}",
        f"  prefix: {report['prefix'] or '(empty)'}",
        f"  obiekty: {report['total_objects']} ({report['total_size_mb']} MB)",
    ]
    if report.get("last_modified_min"):
        lines.append(f"  last_modified: {report['last_modified_min']} .. {report['last_modified_max']}")
    lines.append("  wg prefiksu:")
    for name, data in report["by_top_prefix"].items():
        lines.append(f"    {name}: count={data['count']}, size_mb={data['size'] / (1024 * 1024):.2f}")
    lines.append("  wg rozszerzenia:")
    for name, data in report["by_extension"].items():
        lines.append(f"    {name}: count={data['count']}, size_mb={data['size'] / (1024 * 1024):.2f}")
    lines.append(f"  kraje z kluczy mecze/<kraj>.json: {report['country_count']}")
    if report["country_slugs"]:
        lines.append("    " + ", ".join(report["country_slugs"]))
    lines.append(f"  inne klucze: {len(report['other_keys'])}")
    for key in report["other_keys"][:50]:
        lines.append(f"    {key}")
    if len(report["other_keys"]) > 50:
        lines.append(f"    ... ({len(report['other_keys']) - 50} więcej)")
    lines.append("  największe obiekty:")
    for obj in report["largest_objects"]:
        lines.append(f"    {obj['key']} ({obj['size'] / (1024 * 1024):.2f} MB)")
    lines.append("OK: True")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Sonda schematu pojedynczego pliku JSON
# ---------------------------------------------------------------------------


CATEGORICAL_CANDIDATES = {"country", "league", "stage", "source", "season", "competition", "status"}
MINUTE_RE = re.compile(r"^(\d+)(?:\+(\d+))?$")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _goals_stats(scanned: Sequence[Any]) -> dict[str, Any] | None:
    """Statystyka listy strzelców `goals` ze zeskanowanych rekordów."""
    if not any(isinstance(r, Mapping) and "goals" in r for r in scanned):
        return None
    completeness: Counter[str] = Counter()
    deficit: Counter[int] = Counter()
    entries_total = 0
    element_key_sets: Counter[tuple[str, ...]] = Counter()
    element_field_types: dict[str, set[str]] = defaultdict(set)
    minute_formats: Counter[str] = Counter()
    minute_bases: list[int] = []
    stoppages: list[int] = []
    penalty_true = own_goal_true = 0
    sides: Counter[str] = Counter()
    players: Counter[str] = Counter()
    for record in scanned:
        if not isinstance(record, Mapping):
            continue
        goals = record.get("goals")
        ft_home, ft_away = record.get("ft_home"), record.get("ft_away")
        played = _is_int(ft_home) and _is_int(ft_away)
        goal_list = goals if isinstance(goals, list) else []
        if not played:
            completeness["unplayed_with_goals" if goal_list else "unplayed_empty"] += 1
        elif not goal_list:
            completeness["missing"] += 1
        elif len(goal_list) == ft_home + ft_away:
            completeness["exact"] += 1
        elif len(goal_list) < ft_home + ft_away:
            completeness["partial"] += 1
        else:
            completeness["overfull"] += 1
        if played and goal_list:
            deficit[len(goal_list) - (ft_home + ft_away)] += 1
        entries_total += len(goal_list)
        for goal in goal_list:
            if not isinstance(goal, Mapping):
                element_key_sets[(f"<{json_type(goal)}>",)] += 1
                continue
            element_key_sets[tuple(sorted(str(k) for k in goal))] += 1
            for sub_key, sub_value in goal.items():
                element_field_types[str(sub_key)].add(json_type(sub_value))
            minute_raw = str(goal.get("minute", ""))
            minute_match = MINUTE_RE.match(minute_raw)
            if minute_match:
                minute_formats["stoppage" if minute_match.group(2) else "digits"] += 1
                minute_bases.append(int(minute_match.group(1)))
                if minute_match.group(2):
                    stoppages.append(int(minute_match.group(2)))
            else:
                minute_formats["other"] += 1
            if goal.get("penalty") is True:
                penalty_true += 1
            if goal.get("own_goal") is True:
                own_goal_true += 1
            sides[str(goal.get("team"))] += 1
            player = goal.get("player")
            if isinstance(player, str) and player.strip():
                players[player.strip()] += 1
    return {
        "entries_total": entries_total,
        "completeness": dict(sorted(completeness.items())),
        "deficit_len_minus_ft": {str(k): deficit[k] for k in sorted(deficit)},
        "element_key_sets": [
            {"keys": list(keys), "count": count} for keys, count in element_key_sets.most_common(10)
        ],
        "element_field_types": {k: sorted(v) for k, v in sorted(element_field_types.items())},
        "minute_formats": dict(sorted(minute_formats.items())),
        "minute_base_min": min(minute_bases) if minute_bases else None,
        "minute_base_max": max(minute_bases) if minute_bases else None,
        "stoppage_max": max(stoppages) if stoppages else None,
        "penalty_true": penalty_true,
        "own_goal_true": own_goal_true,
        "sides": dict(sorted(sides.items())),
        "distinct_players": len(players),
        "top_players": [{"player": name, "goals": count} for name, count in players.most_common(15)],
    }


def _odds_stats(scanned: Sequence[Any]) -> dict[str, Any] | None:
    """Statystyka kursów odds_/be_/op_ i be_odds_by_book ze zeskanowanych rekordów."""
    groups = {
        "odds": ("odds_home", "odds_draw", "odds_away", "odds_books"),
        "be_odds": ("be_odds_home", "be_odds_draw", "be_odds_away", "be_odds_books"),
        "op_odds": ("op_odds_home", "op_odds_draw", "op_odds_away", "op_odds_books"),
    }
    if not any(
        isinstance(r, Mapping) and any(field in r for fields in groups.values() for field in fields)
        for r in scanned
    ):
        return None

    group_stats: dict[str, Any] = {}
    for name, (f_home, f_draw, f_away, f_books) in groups.items():
        nonnull = Counter()
        complete = 0
        books_values: Counter[str] = Counter()
        for record in scanned:
            if not isinstance(record, Mapping):
                continue
            values = [record.get(f_home), record.get(f_draw), record.get(f_away)]
            for outcome, value in zip(("home", "draw", "away"), values, strict=True):
                if _is_number(value):
                    nonnull[outcome] += 1
            if all(_is_number(v) for v in values):
                complete += 1
            books = record.get(f_books)
            if _is_int(books):
                books_values[str(books)] += 1
        group_stats[name] = {
            "nonnull": dict(nonnull),
            "complete_triples": complete,
            "books_distribution": dict(sorted(books_values.items(), key=lambda kv: int(kv[0]))),
        }

    def triple(record: Mapping, fields: tuple[str, str, str]) -> tuple[Any, Any, Any] | None:
        values = [record.get(f) for f in fields]
        return tuple(values) if all(_is_number(v) for v in values) else None  # type: ignore[return-value]

    def by_book_max(record: Mapping) -> tuple[Any, Any, Any] | None:
        entries = record.get("be_odds_by_book")
        if not isinstance(entries, list) or not entries:
            return None
        maxima = []
        for outcome in ("home", "draw", "away"):
            values = [e[outcome] for e in entries if isinstance(e, Mapping) and _is_number(e.get(outcome))]
            if not values:
                return None
            maxima.append(max(values))
        return tuple(maxima)

    comparisons = {
        "odds_vs_be": {"comparable": 0, "equal": 0},
        "odds_vs_by_book_max": {"comparable": 0, "equal": 0},
        "be_vs_by_book_max": {"comparable": 0, "equal": 0},
    }
    by_book_books: Counter[str] = Counter()
    by_book_entries = 0
    by_book_matches = 0
    by_book_key_sets: Counter[tuple[str, ...]] = Counter()
    books_per_match: Counter[str] = Counter()
    books_consistent = books_mismatch = 0
    for record in scanned:
        if not isinstance(record, Mapping):
            continue
        odds_t = triple(record, groups["odds"][:3])
        be_t = triple(record, groups["be_odds"][:3])
        max_t = by_book_max(record)
        for key, left, right in (
            ("odds_vs_be", odds_t, be_t),
            ("odds_vs_by_book_max", odds_t, max_t),
            ("be_vs_by_book_max", be_t, max_t),
        ):
            if left is not None and right is not None:
                comparisons[key]["comparable"] += 1
                if left == right:
                    comparisons[key]["equal"] += 1
        entries = record.get("be_odds_by_book")
        if isinstance(entries, list):
            books_per_match[str(len(entries))] += 1
            if entries:
                by_book_matches += 1
            be_books = record.get("be_odds_books")
            if _is_int(be_books):
                if len(entries) == be_books:
                    books_consistent += 1
                else:
                    books_mismatch += 1
            for entry in entries:
                if isinstance(entry, Mapping):
                    by_book_entries += 1
                    by_book_key_sets[tuple(sorted(str(k) for k in entry))] += 1
                    if isinstance(entry.get("book"), str):
                        by_book_books[entry["book"]] += 1

    return {
        "groups": group_stats,
        "comparisons": comparisons,
        "by_book": {
            "matches_with_entries": by_book_matches,
            "entries_total": by_book_entries,
            "distinct_books": len(by_book_books),
            "books": [{"book": name, "entries": count} for name, count in by_book_books.most_common(30)],
            "entry_key_sets": [
                {"keys": list(keys), "count": count} for keys, count in by_book_key_sets.most_common(5)
            ],
            "books_per_match_distribution": dict(sorted(books_per_match.items(), key=lambda kv: int(kv[0]))),
            "be_odds_books_consistent": books_consistent,
            "be_odds_books_mismatch": books_mismatch,
        },
    }


_DUPLICATE_KEY_FIELDS = (
    "country",
    "league",
    "stage",
    "match_date",
    "kickoff_time",
    "home_team",
    "away_team",
    "ht_home",
    "ht_away",
    "ft_home",
    "ft_away",
    "source",
)


def _duplicate_stats(scanned: Sequence[Any]) -> dict[str, Any] | None:
    if not any(isinstance(r, Mapping) and "source_match_id" in r for r in scanned):
        return None
    ids: Counter[str] = Counter()
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    missing = 0
    for record in scanned:
        if not isinstance(record, Mapping):
            continue
        value = record.get("source_match_id")
        if isinstance(value, str) and value.strip():
            ids[value.strip()] += 1
            source_value = record.get("source")
            source_name = source_value.strip() if isinstance(source_value, str) else ""
            groups.setdefault((source_name, value.strip()), []).append(record)
        else:
            missing += 1
    duplicate_ids = {name: count for name, count in ids.most_common() if count > 1}

    # Porównanie grup duplikatów wg klucza loadera (source, source_match_id):
    # czy zdublowane rekordy to dokładne kopie, czy różnią się datą/drużynami/wynikiem?
    duplicate_groups = {key: recs for key, recs in groups.items() if len(recs) > 1}
    identical_groups = 0
    identical_extra = 0
    same_key_fields: Counter[str] = Counter()
    differing_key_fields: Counter[str] = Counter()
    differing_any_fields: Counter[str] = Counter()
    same_date_teams = 0
    same_date_teams_score = 0
    group_sizes: Counter[int] = Counter()
    missing_sentinel = object()
    for recs in duplicate_groups.values():
        group_sizes[len(recs)] += 1
        first = recs[0]
        if all(rec == first for rec in recs[1:]):
            identical_groups += 1
            identical_extra += len(recs) - 1
        same_fields: set[str] = set()
        for field in _DUPLICATE_KEY_FIELDS:
            values = [rec.get(field, missing_sentinel) for rec in recs]
            if all(v == values[0] for v in values[1:]):
                same_key_fields[field] += 1
                same_fields.add(field)
            else:
                differing_key_fields[field] += 1
        if {"match_date", "home_team", "away_team"} <= same_fields:
            same_date_teams += 1
        if {"match_date", "home_team", "away_team", "ht_home", "ht_away", "ft_home", "ft_away"} <= same_fields:
            same_date_teams_score += 1
        all_keys: set[str] = set()
        for rec in recs:
            all_keys.update(str(k) for k in rec)
        for field in all_keys:
            values = [rec.get(field, missing_sentinel) for rec in recs]
            if not all(v == values[0] for v in values[1:]):
                differing_any_fields[field] += 1

    return {
        "nonnull": sum(ids.values()),
        "missing_or_empty": missing,
        "distinct": len(ids),
        "duplicate_ids_count": len(duplicate_ids),
        "duplicate_extra_records": sum(count - 1 for count in duplicate_ids.values()),
        "duplicate_ids_sample": dict(list(duplicate_ids.items())[:20]),
        "duplicate_groups_by_source_id": len(duplicate_groups),
        "identical_groups": identical_groups,
        "differing_groups": len(duplicate_groups) - identical_groups,
        "identical_extra_records": identical_extra,
        "group_sizes": {str(size): group_sizes[size] for size in sorted(group_sizes)},
        "max_group_size": max((len(r) for r in duplicate_groups.values()), default=0),
        "same_date_and_teams_groups": same_date_teams,
        "same_date_teams_and_score_groups": same_date_teams_score,
        "same_key_field_groups": dict(sorted(same_key_fields.items())),
        "differing_key_field_groups": dict(sorted(differing_key_fields.items())),
        "differing_any_field_groups_top": dict(differing_any_fields.most_common(15)),
    }


def _probe_records(records: Sequence[Any], *, max_scan: int | None = MAX_PROBE_RECORDS) -> dict[str, Any]:
    scanned = list(records if max_scan is None else records[:max_scan])
    field_types: dict[str, set[str]] = defaultdict(set)
    field_presence: Counter[str] = Counter()
    field_nulls: Counter[str] = Counter()
    nested: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    array_items: dict[str, set[str]] = defaultdict(set)
    date_values: dict[str, list[str]] = defaultdict(list)
    date_seen: dict[str, int] = defaultdict(int)
    string_seen: dict[str, int] = defaultdict(int)
    distinct: dict[str, set[Any]] = defaultdict(set)
    distinct_overflow: set[str] = set()
    candidate_distinct: dict[str, set[Any]] = defaultdict(set)
    dict_count = 0

    for record in scanned:
        if not isinstance(record, Mapping):
            continue
        dict_count += 1
        for field, value in record.items():
            field = str(field)
            field_types[field].add(json_type(value))
            field_presence[field] += 1
            if value is None:
                field_nulls[field] += 1
            if isinstance(value, Mapping):
                for sub_key, sub_value in value.items():
                    nested[field][str(sub_key)].add(json_type(sub_value))
            elif isinstance(value, list):
                for item in value[:20]:
                    array_items[field].add(json_type(item))
            if isinstance(value, str):
                string_seen[field] += 1
                if DATE_RE.match(value):
                    date_seen[field] += 1
                    date_values[field].append(value)
            if isinstance(value, (str, int, float, bool)) and field not in distinct_overflow:
                bucket = distinct[field]
                if len(bucket) < MAX_DISTINCT or value in bucket:
                    bucket.add(value)
                elif len(bucket) >= MAX_DISTINCT:
                    distinct_overflow.add(field)
            if field in CATEGORICAL_CANDIDATES and isinstance(value, (str, int, float, bool)):
                candidate_distinct[field].add(value)

    date_ranges: dict[str, Any] = {}
    for field, values in date_values.items():
        # Pole raportujemy jako datopodobne, gdy prawie wszystkie stringi są datami.
        if string_seen[field] and date_seen[field] >= max(1, int(0.8 * string_seen[field])):
            date_ranges[field] = {"min": min(values), "max": max(values), "count": len(values)}

    categorical: dict[str, list[Any]] = {}
    for field, values in distinct.items():
        if field not in distinct_overflow and values:
            categorical[field] = sorted(values, key=lambda v: str(v))

    return {
        "records_total": len(records),
        "records_scanned": len(scanned),
        "dict_records": dict_count,
        "fields": {
            field: {
                "types": sorted(field_types[field]),
                "presence": field_presence[field],
                "nulls": field_nulls[field],
            }
            for field in sorted(field_types)
        },
        "nested_object_fields": {
            field: {sub: sorted(types) for sub, types in sorted(subs.items())}
            for field, subs in sorted(nested.items())
        },
        "array_fields": {field: sorted(types) for field, types in sorted(array_items.items())},
        "date_ranges": date_ranges,
        "categorical_fields": categorical,
        "candidate_distinct_counts": {f: len(v) for f, v in sorted(candidate_distinct.items())},
        "candidate_distinct_values": {
            f: sorted(v, key=lambda x: str(x))
            for f, v in sorted(candidate_distinct.items())
            if len(v) <= 50
        },
        "goals": _goals_stats(scanned),
        "odds": _odds_stats(scanned),
        "duplicates": _duplicate_stats(scanned),
    }


def probe_payload(payload: Any, *, full_scan: bool = False) -> dict[str, Any]:
    max_scan = None if full_scan else MAX_PROBE_RECORDS
    result: dict[str, Any] = {"top_level_type": json_type(payload)}
    if isinstance(payload, Mapping):
        result["top_level_keys"] = [str(k) for k in payload]
        result["provenance"] = {
            key: _short_value(payload[key]) for key in PROVENANCE_KEYS if key in payload
        }
        matches = payload.get("matches")
        if isinstance(matches, list):
            result["matches"] = _probe_records(matches, max_scan=max_scan)
            count_field = payload.get("count")
            result["count_field_matches"] = (count_field == len(matches)) if isinstance(count_field, int) else None
        result["other_list_fields"] = {
            str(key): {
                "count": len(value),
                "first_record_keys": [str(k) for k in value[0]] if value and isinstance(value[0], Mapping) else None,
            }
            for key, value in payload.items()
            if key != "matches" and isinstance(value, list)
        }
    elif isinstance(payload, list):
        result["records"] = _probe_records(payload, max_scan=max_scan)
    return result


def probe_key(client: Any, bucket: str, key: str, *, full_scan: bool = False) -> dict[str, Any]:
    started = time.monotonic()
    head: dict[str, Any] | None = None
    if hasattr(client, "head_object"):
        try:
            head = head_object_info(client, bucket, key)
        except Exception:  # noqa: BLE001 — sonda nie wywala się na braku head_object w stubach
            head = None
    payload = get_json(client, bucket, key)
    duration_ms = int((time.monotonic() - started) * 1000)
    return {
        "key": key,
        "head": head,
        "duration_ms": duration_ms,
        "schema": probe_payload(payload, full_scan=full_scan),
        "full_scan": full_scan,
    }


def format_probe_text(report: Mapping[str, Any]) -> str:
    schema = report["schema"]
    lines = [f"Sonda schematu: {report['key']}"]
    head = report.get("head") or {}
    if head.get("size"):
        lines.append(f"  size_mb: {head['size'] / (1024 * 1024):.2f}")
    if head.get("last_modified"):
        lines.append(f"  last_modified: {head['last_modified']}")
    lines.append(f"  top_level_type: {schema['top_level_type']}")
    if schema.get("top_level_keys") is not None:
        lines.append(f"  top_level_keys: {', '.join(schema['top_level_keys'])}")
    if schema.get("provenance"):
        prov = ", ".join(f"{k}={v!r}" for k, v in schema["provenance"].items())
        lines.append(f"  provenance: {prov}")
    records_info = schema.get("matches") or schema.get("records")
    if records_info is not None:
        label = "matches" if schema.get("matches") is not None else "records"
        lines.append(
            f"  {label}: records={records_info['records_total']}, scanned={records_info['records_scanned']}, "
            f"dict_records={records_info['dict_records']}"
        )
        if "count_field_matches" in schema and schema["count_field_matches"] is not None:
            lines.append(f"  count_field_matches: {schema['count_field_matches']}")
        lines.append("  pola rekordów:")
        for field, info in records_info["fields"].items():
            lines.append(
                f"    {field}: types={','.join(info['types'])}, presence={info['presence']}, nulls={info['nulls']}"
            )
        if records_info["nested_object_fields"]:
            lines.append("  pola zagnieżdżone (obiekt -> podklucze):")
            for field, subs in records_info["nested_object_fields"].items():
                rendered = ", ".join(f"{sub}({','.join(types)})" for sub, types in subs.items())
                lines.append(f"    {field}: {rendered}")
        if records_info["array_fields"]:
            lines.append("  pola tablicowe (typy elementów):")
            for field, types in records_info["array_fields"].items():
                lines.append(f"    {field}: {','.join(types)}")
        if records_info["date_ranges"]:
            lines.append("  zakresy dat:")
            for field, rng in records_info["date_ranges"].items():
                lines.append(f"    {field}: {rng['min']} .. {rng['max']} (n={rng['count']})")
        if records_info.get("candidate_distinct_counts"):
            lines.append("  liczności wartości (distinct):")
            for field, count in records_info["candidate_distinct_counts"].items():
                lines.append(f"    {field}: distinct={count}")
        if records_info["categorical_fields"]:
            lines.append("  wartości kategoryczne:")
            for field, values in records_info["categorical_fields"].items():
                lines.append(f"    {field}: {values}")
        if records_info.get("candidate_distinct_values"):
            lines.append("  wartości pól kandydackich (<=50 distinct):")
            for field, values in records_info["candidate_distinct_values"].items():
                lines.append(f"    {field}: {values}")
        goals = records_info.get("goals")
        if goals:
            lines.append("  strzelcy (goals):")
            lines.append(f"    entries_total: {goals['entries_total']}")
            lines.append(f"    completeness: {goals['completeness']}")
            lines.append(f"    deficit_len_minus_ft: {goals['deficit_len_minus_ft']}")
            lines.append(f"    element_key_sets: {goals['element_key_sets']}")
            lines.append(f"    minute_formats: {goals['minute_formats']}")
            lines.append(
                f"    minute_base: {goals['minute_base_min']}..{goals['minute_base_max']}, "
                f"stoppage_max: {goals['stoppage_max']}"
            )
            lines.append(f"    penalty_true: {goals['penalty_true']}, own_goal_true: {goals['own_goal_true']}")
            lines.append(f"    sides: {goals['sides']}, distinct_players: {goals['distinct_players']}")
            lines.append(f"    top_players: {[(p['player'], p['goals']) for p in goals['top_players']]}")
        odds = records_info.get("odds")
        if odds:
            lines.append("  kursy:")
            for group, data in odds["groups"].items():
                lines.append(
                    f"    {group}: nonnull={data['nonnull']}, complete_triples={data['complete_triples']}, "
                    f"books_distribution={data['books_distribution']}"
                )
            lines.append(f"    comparisons: {odds['comparisons']}")
            by_book = odds["by_book"]
            lines.append(
                f"    be_odds_by_book: matches={by_book['matches_with_entries']}, entries={by_book['entries_total']}, "
                f"distinct_books={by_book['distinct_books']}, books_per_match={by_book['books_per_match_distribution']}"
            )
            lines.append(f"    books: {[(b['book'], b['entries']) for b in by_book['books']]}")
            lines.append(f"    entry_key_sets: {by_book['entry_key_sets']}")
            lines.append(
                f"    be_odds_books_consistent: {by_book['be_odds_books_consistent']}, "
                f"be_odds_books_mismatch: {by_book['be_odds_books_mismatch']}"
            )
        duplicates = records_info.get("duplicates")
        if duplicates:
            lines.append(
                f"  duplikaty source_match_id: distinct={duplicates['distinct']}, "
                f"duplicate_ids={duplicates['duplicate_ids_count']}, extra={duplicates['duplicate_extra_records']}, "
                f"missing={duplicates['missing_or_empty']}"
            )
            if duplicates.get("duplicate_groups_by_source_id"):
                lines.append(
                    f"    duplikaty-check: groups_by_source_id={duplicates['duplicate_groups_by_source_id']}, "
                    f"identical_groups={duplicates['identical_groups']}, differing_groups={duplicates['differing_groups']}, "
                    f"identical_extra={duplicates['identical_extra_records']}, max_group={duplicates['max_group_size']}, "
                    f"group_sizes={duplicates['group_sizes']}"
                )
                lines.append(
                    f"    duplikaty-check same: date_and_teams={duplicates['same_date_and_teams_groups']}, "
                    f"date_teams_score={duplicates['same_date_teams_and_score_groups']}"
                )
                lines.append(
                    f"    duplikaty-check differing_top: {duplicates['differing_any_field_groups_top']}"
                )
    if schema.get("other_list_fields"):
        lines.append("  inne pola-listy:")
        for field, info in schema["other_list_fields"].items():
            lines.append(f"    {field}: count={info['count']}")
    lines.append("OK: True")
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
        prog="src.inventory",
        description="Inwentaryzacja bucketa Tigris i sonda schematu plików mecze/<kraj>.json (tylko odczyt).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", dest="list_mode", help="Wypisz inwentaryzację obiektów pod prefiksem.")
    group.add_argument(
        "--probe-key",
        action="append",
        dest="probe_keys",
        metavar="KEY",
        help="Pobierz i zsonduj plik o podanym kluczu, np. mecze/poland.json. Można powtarzać.",
    )
    parser.add_argument(
        "--prefix",
        default=None,
        help="Prefiks do listowania (domyślnie: TIGRIS_PREFIX albo mecze/). Puste \"\" = cały bucket.",
    )
    parser.add_argument(
        "--full-scan",
        action="store_true",
        help="Sonda v2: skanuj WSZYSTKIE rekordy pliku (domyślnie pierwsze 10000).",
    )
    parser.add_argument("--no-dotenv", action="store_true", help="Nie wczytuj pliku .env.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Wypisz raport jako JSON.")
    parser.add_argument("--report-out", metavar="FILE", help="Zapisz ten sam raport dodatkowo do pliku (np. do publikacji w repo).")
    args = parser.parse_args(argv)

    settings, missing = _try_settings(use_dotenv=not args.no_dotenv)
    if settings is None:
        print(format_config_report(missing), file=sys.stderr)
        return 2

    prefix = (settings.prefix or "mecze/") if args.prefix is None else args.prefix.lstrip("/")
    try:
        client = build_s3_client(settings)
    except RuntimeError as exc:
        print(f"FAIL — {_redact(str(exc), settings)}", file=sys.stderr)
        return 1

    if args.list_mode:
        try:
            objects = list_object_infos(client, settings.bucket, prefix)
            report = inventory_report(objects, bucket=settings.bucket, prefix=prefix)
        except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zamiast stack trace
            print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
            return 1
        if args.json_output:
            payload = {k: v for k, v in report.items() if k != "objects"}
            payload["objects"] = report["objects"]
            output_text = json.dumps(payload, ensure_ascii=False, indent=2)
        else:
            output_text = format_inventory_text(report)
        print(output_text)
        if args.report_out:
            try:
                out_path = Path(args.report_out)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(output_text + "\n", encoding="utf-8")
            except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zapisu raportu
                print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
                return 1
        return 0

    # Tryb sondy: błędy pojedynczych kluczy nie zatrzymują pozostałych.
    reports: list[dict[str, Any]] = []
    failures: list[str] = []
    for key in args.probe_keys or []:
        clean_key = key.strip()
        if not clean_key:
            continue
        try:
            reports.append(probe_key(client, settings.bucket, clean_key, full_scan=args.full_scan))
        except Exception as exc:  # noqa: BLE001 — raportujemy per klucz
            failures.append(f"{clean_key}: {_redact(f'{type(exc).__name__}: {exc}', settings)}")

    if args.json_output:
        output_text = json.dumps(
            {"bucket": settings.bucket, "probes": reports, "failures": failures, "ok": not failures},
            ensure_ascii=False,
            indent=2,
        )
    else:
        parts = [format_probe_text(report) for report in reports]
        lines = ["\n\n".join(parts)] if parts else []
        lines.extend(f"[FAIL] {failure}" for failure in failures)
        lines.append(f"OK: {not failures}")
        output_text = "\n".join(lines)
    print(output_text)
    if args.report_out:
        try:
            out_path = Path(args.report_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(output_text + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zapisu raportu
            print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
            return 1
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
