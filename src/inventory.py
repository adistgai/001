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


def _probe_records(records: Sequence[Any]) -> dict[str, Any]:
    scanned = list(records[:MAX_PROBE_RECORDS])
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
    }


def probe_payload(payload: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"top_level_type": json_type(payload)}
    if isinstance(payload, Mapping):
        result["top_level_keys"] = [str(k) for k in payload]
        result["provenance"] = {
            key: _short_value(payload[key]) for key in PROVENANCE_KEYS if key in payload
        }
        matches = payload.get("matches")
        if isinstance(matches, list):
            result["matches"] = _probe_records(matches)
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
        result["records"] = _probe_records(payload)
    return result


def probe_key(client: Any, bucket: str, key: str) -> dict[str, Any]:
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
        "schema": probe_payload(payload),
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
        if records_info["categorical_fields"]:
            lines.append("  wartości kategoryczne:")
            for field, values in records_info["categorical_fields"].items():
                lines.append(f"    {field}: {values}")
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
    parser.add_argument("--no-dotenv", action="store_true", help="Nie wczytuj pliku .env.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Wypisz raport jako JSON.")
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
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(format_inventory_text(report))
        return 0

    # Tryb sondy: błędy pojedynczych kluczy nie zatrzymują pozostałych.
    reports: list[dict[str, Any]] = []
    failures: list[str] = []
    for key in args.probe_keys or []:
        clean_key = key.strip()
        if not clean_key:
            continue
        try:
            reports.append(probe_key(client, settings.bucket, clean_key))
        except Exception as exc:  # noqa: BLE001 — raportujemy per klucz
            failures.append(f"{clean_key}: {_redact(f'{type(exc).__name__}: {exc}', settings)}")

    if args.json_output:
        print(
            json.dumps(
                {"bucket": settings.bucket, "probes": reports, "failures": failures, "ok": not failures},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for report in reports:
            print(format_probe_text(report))
            print()
        for failure in failures:
            print(f"[FAIL] {failure}")
        print(f"OK: {not failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
