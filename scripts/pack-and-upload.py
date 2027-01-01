#!/usr/bin/env python3
"""
Pakuje pliki JSON w miesieczne (lub dzienne) paczki .json.gz / .ndjson.gz
i wysyla je do Backblaze B2 (S3-compatible API).

Uzycie:
    python scripts/pack-and-upload.py --src dane/ --group month --gzip --dry-run
    python scripts/pack-and-upload.py --src dane/ --group month --gzip --upload
    python scripts/pack-and-upload.py --src dane/ --to-parquet --upload

Wymagania:
    pip install boto3 python-dotenv
    (opcjonalnie, dla --to-parquet: pip install pyarrow)

Zmienne srodowiskowe (.env):
    B2_ENDPOINT=https://s3.eu-central-003.backblazeb2.com
    B2_KEY_ID=...
    B2_APP_KEY=...
    B2_BUCKET=mecze-archiwum
    B2_REGION=eu-central-003
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # dotenv jest opcjonalny
    pass


# ---------------------------------------------------------------- zbieranie

def iter_json_files(src: Path) -> Iterator[Path]:
    """Rekurencyjnie zwraca pliki .json / .jsonl / .ndjson, posortowane."""
    patterns = ("*.json", "*.jsonl", "*.ndjson")
    seen: list[Path] = []
    for pat in patterns:
        seen.extend(src.rglob(pat))
    for path in sorted(set(seen)):
        if path.is_file():
            yield path


def record_date(path: Path, obj: dict | None) -> datetime | None:
    """
    Probuje ustalic date rekordu/pliku.
    Kolejnosc: pole w JSON -> data z nazwy pliku -> mtime pliku.
    """
    if obj:
        for key in ("date", "data", "match_date", "kickoff", "utcDate", "startTime"):
            raw = obj.get(key)
            if isinstance(raw, str) and len(raw) >= 10:
                try:
                    return datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError:
                    pass

    # data z nazwy, np. 2024-01-15.json / 20240115
    stem = path.stem
    for fmt, width in (("%Y-%m-%d", 10), ("%Y%m%d", 8), ("%Y_%m_%d", 10)):
        for i in range(0, max(0, len(stem) - width) + 1):
            chunk = stem[i:i + width]
            try:
                return datetime.strptime(chunk, fmt)
            except ValueError:
                continue

    return datetime.fromtimestamp(path.stat().st_mtime)


def group_key(dt: datetime, group: str) -> str:
    """Zwraca prefiks w buckecie: mecze/2024/01/15 lub mecze/2024/01."""
    if group == "day":
        return f"mecze/{dt:%Y/%m/%d}"
    if group == "year":
        return f"mecze/{dt:%Y}"
    return f"mecze/{dt:%Y/%m}"  # domyslnie month


# ---------------------------------------------------------------- pakowanie

def parse_json_file(path: Path) -> list[dict]:
    """Wczytuje plik JSON: obsluga tablicy, pojedynczego obiektu i NDJSON."""
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
        return [data] if isinstance(data, dict) else []
    except json.JSONDecodeError:
        # sprobuj NDJSON
        out = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    out.append(obj)
            except json.JSONDecodeError:
                continue
        return out


def build_bundles(src: Path, group: str) -> dict[str, list[dict]]:
    """Grupuje rekordy w paczki wedlug prefiksu daty."""
    bundles: dict[str, list[dict]] = {}
    for path in iter_json_files(src):
        records = parse_json_file(path)
        for rec in records:
            dt = record_date(path, rec)
            if dt is None:
                continue
            bundles.setdefault(group_key(dt, group), []).append(rec)
    return bundles


def write_gzip_ndjson(records: list[dict], out_path: Path) -> int:
    """Zapisuje rekordy jako NDJSON w gzip. Zwraca liczbe bajtow wynikowych."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wt", encoding="utf-8", compresslevel=9) as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")))
            fh.write("\n")
    return out_path.stat().st_size


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- upload

def make_s3_client():
    required = ["B2_ENDPOINT", "B2_KEY_ID", "B2_APP_KEY", "B2_BUCKET"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        sys.exit(f"BLAD: brakuje zmiennych srodowiskowych: {', '.join(missing)}")

    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        sys.exit("BLAD: brak boto3. Zainstaluj: pip install boto3")

    return boto3.client(
        "s3",
        endpoint_url=os.environ["B2_ENDPOINT"],
        aws_access_key_id=os.environ["B2_KEY_ID"],
        aws_secret_access_key=os.environ["B2_APP_KEY"],
        region_name=os.getenv("B2_REGION", "us-west-004"),
        config=Config(retries={"max_attempts": 5, "mode": "standard"}),
    )


def upload_file(client, bucket: str, local: Path, key: str) -> None:
    client.upload_file(
        str(local),
        bucket,
        key,
        ExtraArgs={"ContentType": "application/gzip"},
    )


def write_manifest(out_root: Path, entries: Iterable[dict]) -> Path:
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "files": sorted(entries, key=lambda e: e["key"]),
    }
    path = out_root / "_manifest.json"
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description="Pakuje JSON-y i wysyla do B2")
    ap.add_argument("--src", required=True, help="katalog z plikami JSON")
    ap.add_argument("--group", choices=["day", "month", "year"], default="month")
    ap.add_argument("--gzip", action="store_true", help="pakuj do .ndjson.gz")
    ap.add_argument("--out", default="build", help="katalog lokalny na paczki")
    ap.add_argument("--upload", action="store_true", help="wyslij do B2")
    ap.add_argument("--dry-run", action="store_true", help="tylko pokaz plan")
    args = ap.parse_args()

    src = Path(args.src)
    if not src.is_dir():
        sys.exit(f"BLAD: katalog '{src}' nie istnieje")

    out_root = Path(args.out)
    bundles = build_bundles(src, args.group)

    if not bundles:
        sys.exit("BLAD: nie znalazlem zadnych rekordow JSON w katalogu")

    total_records = sum(len(v) for v in bundles.values())
    print(f"Znaleziono {total_records} rekordow w {len(bundles)} paczkach "
          f"(grupowanie: {args.group})")

    entries: list[dict] = []
    total_bytes = 0

    for prefix, records in sorted(bundles.items()):
        # nazwa pliku z pelna data, np. 2024-01.ndjson.gz / 2024-01-15.ndjson.gz
        parts = prefix.removeprefix("mecze/").split("/")
        name = "-".join(parts)  # 2024/01 -> 2024-01,  2024/01/15 -> 2024-01-15
        filename = f"{name}.ndjson.gz" if args.gzip else f"{name}.ndjson"
        local = out_root / prefix / filename

        if args.gzip:
            size = write_gzip_ndjson(records, local)
        else:
            local.parent.mkdir(parents=True, exist_ok=True)
            with local.open("w", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            size = local.stat().st_size

        total_bytes += size
        key = f"{prefix}/{filename}"
        entries.append({
            "key": key,
            "records": len(records),
            "bytes": size,
            "sha256": sha256_of(local),
            "local": str(local),
        })
        print(f"  {key:<40} {len(records):>8} rek.  {size / 1024 / 1024:>7.2f} MB")

    manifest_path = write_manifest(out_root, entries)
    print(f"\nRazem: {total_bytes / 1024 / 1024:.2f} MB w {len(entries)} plikach")
    print(f"Manifest: {manifest_path}")

    if args.dry_run or not args.upload:
        print("\n(dry-run) Nic nie wyslano. Dodaj --upload, zeby wyslac do B2.")
        return 0

    client = make_s3_client()
    bucket = os.environ["B2_BUCKET"]
    print(f"\nWysylam do b2://{bucket} ...")

    for entry in entries:
        upload_file(client, bucket, Path(entry["local"]), entry["key"])
        print(f"  ✅ {entry['key']}")

    upload_file(client, bucket, manifest_path, "_manifest.json")
    print("  ✅ _manifest.json")
    print("\nGotowe.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
