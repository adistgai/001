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

Dziala z KAZDYM magazynem S3-compatible (B2, Tigris, R2, MinIO, Wasabi).

Zmienne srodowiskowe (.env) - uzyj S3_* albo B2_* (zgodnosc wsteczna):
    S3_ENDPOINT=https://s3.eu-central-003.backblazeb2.com
    S3_KEY_ID=...
    S3_APP_KEY=...
    S3_BUCKET=mecze-archiwum
    S3_REGION=eu-central-003        # dla R2/Tigris uzyj: auto
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

VERSION = "2.0 (raw + force + scisle wykrywanie sekretow)"

DOTENV_PATH: str | None = None
try:
    from dotenv import find_dotenv, load_dotenv

    # usecwd=True: szukaj od katalogu, z ktorego uruchomiono skrypt (nie od scripts/)
    DOTENV_PATH = find_dotenv(usecwd=True)
    if DOTENV_PATH:
        load_dotenv(DOTENV_PATH)
except ImportError:  # dotenv jest opcjonalny, ale bez niego .env jest ignorowany
    DOTENV_INSTALLED = False
else:
    DOTENV_INSTALLED = True


# ---------------------------------------------------------------- presety

# Gotowe konfiguracje popularnych magazynow S3-compatible.
# endpoint=None oznacza "musisz podac w .env" (adres zalezny od konta).
PROVIDERS = {
    "tigris": {
        "endpoint": "https://t3.storage.dev",
        "region": "auto",
        "note": "5 GB darmowo, bez karty. Console: https://console.storage.dev",
    },
    "b2": {
        "endpoint": None,  # https://s3.<region>.backblazeb2.com
        "region": None,    # np. eu-central-003
        "note": "10 GB darmowo, bez karty. Endpoint i region z panelu B2.",
    },
    "r2": {
        "endpoint": None,  # https://<ACCOUNT_ID>.r2.cloudflarestorage.com
        "region": "auto",
        "note": "Cloudflare R2 — wymaga karty. Endpoint zawiera ACCOUNT_ID.",
    },
    "wasabi": {
        "endpoint": None,  # https://s3.<region>.wasabisys.com
        "region": None,
        "note": "Wasabi — trial 14 dni, potem platne.",
    },
}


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


def group_key(dt: datetime, group: str, source: Path | None = None) -> str:
    """
    Zwraca prefiks w buckecie.

    day          -> mecze/2024/01/15
    month        -> mecze/2024/01
    year         -> mecze/2024
    country      -> mecze/Anglia            (zachowuje podzial na kraje)
    country-year -> mecze/Anglia/2024
    """
    country = source.stem if source is not None else "inne"

    if group == "country":
        return f"mecze/{country}"
    if group == "country-year":
        return f"mecze/{country}/{dt:%Y}"
    if group == "day":
        return f"mecze/{dt:%Y/%m/%d}"
    if group == "year":
        return f"mecze/{dt:%Y}"
    return f"mecze/{dt:%Y/%m}"  # domyslnie month


# ---------------------------------------------------------------- pakowanie

# Pliki, ktorych nigdy nie wolno wyslac do chmury
BLOCKED_NAMES = {".env", ".env.local", ".env.production", ".env.development"}

# Wzorce WYMAGAJACE dlugiego tokenu — zeby nie lapac zwyklych danych
SECRET_PATTERNS = [
    (re.compile(r"tsec_[A-Za-z0-9_\-]{16,}"), "klucz Tigris (tsec_)"),
    (re.compile(r"tid_[A-Za-z0-9_\-]{16,}"), "klucz Tigris (tid_)"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "klucz AWS (AKIA)"),
    (re.compile(r"ghp_[A-Za-z0-9]{30,}"), "token GitHub"),
    (re.compile(r"-----BEGIN [A-Z ]{0,20}PRIVATE KEY-----"), "klucz prywatny"),
]


def secret_reason(path: Path, text: str) -> str | None:
    """
    Zwraca powod, dla ktorego plik wyglada na zawierajacy sekret.
    None = plik jest czysty. Wymaga dlugiego tokenu, wiec zwykle dane
    (nazwy rynkow, druzyn, id) nie daja falszywych alarmow.
    """
    if path.name in BLOCKED_NAMES or path.name.startswith(".env"):
        return "nazwa pliku wskazuje na konfiguracje (.env)"

    head = text[:131072]  # pierwsze 128 KB wystarczy
    for rx, label in SECRET_PATTERNS:
        match = rx.search(head)
        if match:
            frag = match.group(0)
            return f"{label}: {frag[:10]}..."
    return None


def looks_like_secret(path: Path, text: str) -> bool:
    return secret_reason(path, text) is not None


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


def run_raw(args) -> int:
    """
    Wysyla pliki 1:1 — bez pakowania, bez gzip, bez zmiany nazw.
    Kazdy plik trafia do bucketa pod swoja wlasna nazwa.
    """
    src = Path(args.src)
    if not src.is_dir():
        sys.exit(f"BLAD: katalog '{src}' nie istnieje")

    prefix = (args.prefix or "").strip("/")
    prefix = f"{prefix}/" if prefix else ""

    files: list[Path] = []
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".json", ".jsonl", ".ndjson"}:
            continue
        files.append(path)

    if not files:
        sys.exit(f"BLAD: brak plikow .json w '{src}'")

    entries = []
    skipped = []
    total_bytes = 0

    for path in files:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        reason = None if args.force else secret_reason(path, raw)
        if reason:
            skipped.append(f"{path.relative_to(src)} — {reason}")
            continue
        rel = path.relative_to(src).as_posix()
        key = prefix + rel
        size = path.stat().st_size
        total_bytes += size
        entries.append({"local": str(path), "key": key, "bytes": size})

    print(f"Katalog:  {src}")
    print(f"Plikow:   {len(entries)}")
    print(f"Rozmiar:  {total_bytes / 1024 / 1024:.1f} MB")
    print(f"Prefix:   {prefix or '(brak — pliki w korzeniu bucketa)'}")
    print()
    for e in entries:
        print(f"  {e['key']:<45} {e['bytes'] / 1024 / 1024:>7.2f} MB")

    if skipped:
        print()
        print("⚠️  Pominiete (wygladaja na pliki z sekretami):")
        for name in skipped:
            print(f"   - {name}")

    print()
    print(f"Razem do wyslania: {len(entries)} plikow, "
          f"{total_bytes / 1024 / 1024:.1f} MB")

    if not args.upload:
        print()
        print("(dry-run) Nic nie wyslano. Dodaj --upload, zeby wyslac.")
        return 0

    client, bucket = make_s3_client(args.provider)
    print()
    print(f"Wysylam do s3://{bucket} ...")

    failed = 0
    for e in entries:
        ctype = ("application/x-ndjson" if e["key"].endswith(".ndjson")
                 else "application/json")
        try:
            client.upload_file(e["local"], bucket, e["key"],
                               ExtraArgs={"ContentType": ctype})
            print(f"  ✅ {e['key']}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  ❌ {e['key']}")
            print(f"     {explain_error(exc)}")

    if failed:
        print(f"\n⚠️  {failed} plik(ow) nie zostalo wyslanych.")
        return 1

    print(f"\n✅ Wyslano {len(entries)} plikow "
          f"({total_bytes / 1024 / 1024:.1f} MB). Pliki sa w bucketcie bez zmian.")

    if args.verify:
        print("\nWeryfikacja — co lezy w bucketcie:")
        try:
            paginator = client.get_paginator("list_objects_v2")
            count, total = 0, 0
            for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    count += 1
                    total += obj["Size"]
            print(f"  {count} obiektow, {total / 1024 / 1024:.1f} MB")
        except Exception as exc:  # noqa: BLE001
            print(f"  UWAGA: {explain_error(exc)}")

    return 0


def inspect_source(src: Path, limit: int = 5) -> int:
    """Pokazuje strukture plikow: format, liczbe rekordow, pola, wykryta date."""
    files = list(iter_json_files(src))
    if not files:
        print(f"BLAD: brak plikow .json w '{src}'")
        return 1

    total_bytes = sum(f.stat().st_size for f in files)
    print(f"Katalog: {src}")
    print(f"Plikow JSON: {len(files)}")
    print(f"Rozmiar razem: {total_bytes / 1024 / 1024:.1f} MB")
    print()

    shown = files[:limit] if limit > 0 else files
    grand_total = 0
    date_fields: dict[str, int] = {}

    for path in shown:
        raw = path.read_text(encoding="utf-8", errors="ignore")
        stripped = raw.lstrip()
        if stripped.startswith("["):
            fmt = "tablica JSON"
        elif stripped.startswith("{"):
            fmt = "obiekt JSON lub NDJSON"
        else:
            fmt = "nieznany"

        records = parse_json_file(path)
        grand_total += len(records)
        mb = path.stat().st_size / 1024 / 1024

        print(f"--- {path.name}  ({mb:.1f} MB)")
        print(f"    format:   {fmt}")
        print(f"    rekordow: {len(records)}")

        if records:
            keys = list(records[0].keys())
            print(f"    pola ({len(keys)}): {', '.join(keys[:18])}"
                  + (" ..." if len(keys) > 18 else ""))
            for candidate in ("date", "data", "match_date", "kickoff", "utcDate", "startTime"):
                if candidate in records[0]:
                    date_fields[candidate] = date_fields.get(candidate, 0) + 1
            detected = record_date(path, records[0])
            print(f"    data rekordu: {detected}")
            sample = json.dumps(records[0], ensure_ascii=False)
            print(f"    przyklad: {sample[:320]}")
        print()

    if limit and len(files) > limit:
        print(f"(pokazano {limit} z {len(files)} plikow; wszystkie: --inspect --limit 0)")
        print()

    if date_fields:
        print(f"Pola dat znalezione: {date_fields}")
    else:
        print("⚠️  W zadnym z pokazanych plikow nie ma pola daty —"
              " daty beda brane z nazwy pliku lub daty modyfikacji.")
    print(f"Rekordow w pokazanych plikach: {grand_total}")
    return 0


def build_bundles(src: Path, group: str,
                  add_source: str | None = None,
                  force: bool = False) -> dict[str, list[dict]]:
    """Grupuje rekordy w paczki wedlug prefiksu daty."""
    bundles: dict[str, list[dict]] = {}
    skipped: list[str] = []
    for path in iter_json_files(src):
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            skipped.append(f"{path} (nie da sie odczytac)")
            continue
        reason = None if force else secret_reason(path, raw)
        if reason:
            skipped.append(f"{path} — {reason}")
            continue
        records = parse_json_file(path)
        for rec in records:
            dt = record_date(path, rec)
            if dt is None:
                continue
            if add_source and add_source not in rec:
                rec[add_source] = path.stem
            bundles.setdefault(group_key(dt, group, path), []).append(rec)

    if skipped:
        print("⚠️  Pominiete pliki (nie zostana wyslane):")
        for item in skipped:
            print(f"   - {item}")
        print()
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

def env_first(*names: str, default=None):
    """Zwraca pierwsza ustawiona zmienna sposrod podanych nazw."""
    for name in names:
        val = os.getenv(name)
        if val:
            return val
    return default


def make_s3_client(provider: str | None = None):
    """
    Dziala z dowolnym magazynem S3-compatible:
    Backblaze B2, Tigris, Cloudflare R2, MinIO, Wasabi, AWS S3.

    Zmienne: S3_* albo B2_* (zgodnosc wsteczna).
    `provider` ustawia domyslny endpoint i region (env ma priorytet).
    Zwraca krotke (client, bucket).
    """
    preset = PROVIDERS.get(provider or "", {})
    if provider and provider not in PROVIDERS:
        sys.exit(
            f"BLAD: nieznany provider '{provider}'. "
            f"Dostepne: {', '.join(PROVIDERS)}"
        )

    endpoint = env_first("S3_ENDPOINT", "B2_ENDPOINT", default=preset.get("endpoint"))
    key_id = env_first("S3_KEY_ID", "B2_KEY_ID")
    app_key = env_first("S3_APP_KEY", "B2_APP_KEY")
    bucket = env_first("S3_BUCKET", "B2_BUCKET")
    region = env_first("S3_REGION", "B2_REGION", default=preset.get("region") or "auto")

    missing = [
        label for label, val in (
            ("S3_ENDPOINT / B2_ENDPOINT", endpoint),
            ("S3_KEY_ID / B2_KEY_ID", key_id),
            ("S3_APP_KEY / B2_APP_KEY", app_key),
            ("S3_BUCKET / B2_BUCKET", bucket),
        ) if not val
    ]
    if missing:
        msg = "BLAD: brakuje zmiennych srodowiskowych: " + ", ".join(missing)
        if provider and preset.get("note"):
            msg += f"\n      ({provider}: {preset['note']})"
        elif not provider:
            msg += "\n      Tip: uzyj --provider tigris, zeby nie wpisywac endpointu recznie."
        sys.exit(msg)

    try:
        import boto3
        from botocore.config import Config
    except ImportError:
        sys.exit("BLAD: brak boto3. Zainstaluj: pip install boto3")

    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=key_id,
        aws_secret_access_key=app_key,
        region_name=region,
        config=Config(retries={"max_attempts": 5, "mode": "standard"}),
    )
    return client, bucket


ERROR_HINTS = {
    "AccessDenied": "klucz nie ma uprawnien do tego bucketa "
                    "(w konsoli Tigris: Access Keys -> nadaj dostep do bucketa)",
    "SignatureDoesNotMatch": "zle secret ALBO region != 'auto' "
                             "(dla Tigris/R2 region musi byc 'auto')",
    "InvalidAccessKeyId": "klucz usuniety albo ID i secret sa zamienione "
                          "(ID zaczyna sie od tid_, secret od tsec_)",
    "NoSuchBucket": "bucket nie istnieje albo literowka w S3_BUCKET",
    "EndpointConnectionError": "zly lub nieosiagalny S3_ENDPOINT",
    "InvalidRegion": "region nie pasuje do endpointu",
    "SSLError": "polaczenie przerwane — brak dostepu do sieci/firewall/proxy",
    "ConnectionError": "brak polaczenia z endpointem (siec, VPN, firewall)",
    "ConnectTimeoutError": "timeout — endpoint nie odpowiada",
}


def explain_error(exc: Exception) -> str:
    """Zwraca czytelna podpowiedz dla typowych bledow S3."""
    text = f"{type(exc).__name__}: {exc}"
    for marker, hint in ERROR_HINTS.items():
        if marker.lower() in text.lower():
            return f"{marker} -> {hint}"
    return text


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


# ---------------------------------------------------------------- .env

ENV_TEMPLATE = """# Plik konfiguracyjny — NIE commituj go do Gita (jest w .gitignore).
# Uzupelnij wartosci ponizej i zapisz. Sekrety nigdy nie trafiaja do czatu.

S3_ENDPOINT={endpoint}
S3_KEY_ID=
S3_APP_KEY=
S3_BUCKET=mecze-archiwum
S3_REGION={region}
"""


def env_open_hint(env_path: Path) -> str:
    """Zwraca komende otwarcia pliku dopasowana do systemu."""
    import platform
    system = platform.system()
    if system == "Windows":
        return f'notepad "{env_path}"'
    if system == "Darwin":
        return f'open -e "{env_path}"'
    return f'nano "{env_path}"'


def project_root() -> Path:
    """Katalog glowny repo = katalog nadrzędny wobec scripts/."""
    return Path(__file__).resolve().parent.parent


def init_env(provider: str | None) -> int:
    """Tworzy plik .env w katalogu glownym projektu i podaje pelna sciezke."""
    preset = PROVIDERS.get(provider or "", {})
    root = project_root()
    env_path = root / ".env"

    print(f"Katalog projektu: {root}")
    print(f"Plik .env:        {env_path}")
    print()

    if env_path.exists():
        print("ℹ️  Plik .env JUZ ISTNIEJE — nie nadpisuje go (zeby nie skasowac Twoich kluczy).")
        print("    Otworz go i uzupelnij brakujace wartosci:")
        print(f"    {env_open_hint(env_path)}")
        return 0

    env_path.write_text(
        ENV_TEMPLATE.format(
            endpoint=preset.get("endpoint") or "",
            region=preset.get("region") or "auto",
        ),
        encoding="utf-8",
    )
    print("✅ Utworzylem plik .env w tym miejscu:")
    print(f"   {env_path}")
    print()
    print("Teraz otworz go i wpisz dwie wartosci z konsoli Tigris")
    print("(console.storage.dev -> Access Keys):")
    print("   S3_KEY_ID=tid_...")
    print("   S3_APP_KEY=tsec_...")
    print()
    print("Jak otworzyc:")
    print(f"   {env_open_hint(env_path)}")
    print()
    print("Potem sprawdz:  python scripts/pack-and-upload.py --check --provider tigris")
    return 0


def set_keys(provider: str | None) -> int:
    """Interaktywnie wpisuje klucze do .env (sekret niewidoczny na ekranie)."""
    import getpass

    root = project_root()
    env_path = root / ".env"

    if not env_path.exists():
        init_env(provider)
        print()

    print(f"Plik: {env_path}")
    print("Wklej NOWY klucz z konsoli Tigris (console.storage.dev -> Access Keys).")
    print("Sekret nie bedzie widoczny na ekranie. Anuluj: Ctrl+C")
    print()

    try:
        key_id = input("Access Key ID  (tid_...): ").strip().strip('"').strip("'")
        secret = getpass.getpass("Secret Key     (tsec_..., niewidoczne): ").strip().strip('"').strip("'")
    except (KeyboardInterrupt, EOFError):
        print("\nAnulowano — plik bez zmian.")
        return 1

    problems = []
    if not key_id:
        problems.append("Access Key ID jest pusty")
    elif not key_id.startswith("tid_"):
        problems.append("Access Key ID powinien zaczynac sie od 'tid_'")
    if not secret:
        problems.append("Secret jest pusty")
    elif not secret.startswith("tsec_"):
        problems.append("Secret powinien zaczynac sie od 'tsec_'")
    if problems:
        print("\n❌ Nie zapisano:")
        for pr in problems:
            print(f"   - {pr}")
        return 1

    lines = env_path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        if line.startswith("S3_KEY_ID="):
            lines[i] = f"S3_KEY_ID={key_id}"
        elif line.startswith("S3_APP_KEY="):
            lines[i] = f"S3_APP_KEY={secret}"
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    masked = f"{key_id[:6]}...{key_id[-4:]}"
    print(f"\n✅ Zapisano do .env")
    print(f"   S3_KEY_ID  {masked}")
    print(f"   S3_APP_KEY ******** (zapisany, nie pokazuje sie)")
    print()
    print("Teraz sprawdz:  python scripts/pack-and-upload.py --check --provider tigris")
    return 0


def list_buckets(provider: str | None) -> int:
    """Diagnostyka: pokazuje wszystkie buckety widoczne dla klucza."""
    client, configured = make_s3_client(provider)
    print(f"Endpoint: {client.meta.endpoint_url}")
    print(f"Bucket w .env: {configured}")
    print()
    print("Buckety widoczne dla tego klucza:")
    try:
        resp = client.list_buckets()
        buckets = resp.get("Buckets", [])
        if not buckets:
            print("  (zadnych — klucz nie ma uprawnien na poziomie konta)")
            print("  To normalne dla klucza zawezonego do jednego bucketa.")
        for b in buckets:
            name = b["Name"]
            mark = "  <-- uzywa go .env" if name == configured else ""
            print(f"  - {name}{mark}")
        if buckets and configured not in [b["Name"] for b in buckets]:
            print()
            print(f"⚠️  Bucketa '{configured}' NIE MA na liscie — sprawdz nazwe w .env")
    except Exception as exc:  # noqa: BLE001
        print(f"  (brak dostepu do listy bucketow: {type(exc).__name__})")
        print("  To normalne dla klucza zawezonego do jednego bucketa.")

    print()
    print(f"Test dostepu do bucketa '{configured}' (HeadBucket):")
    try:
        client.head_bucket(Bucket=configured)
        print("  ✅ bucket istnieje i klucz ma do niego dostep")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"  ❌ {explain_error(exc)}")
        print()
        print("Co sprawdzic:")
        print("  1. Czy bucket o tej nazwie istnieje (konsola -> Buckets)?")
        print("  2. Czy klucz ma przypisany TEN bucket (konsola -> Access Keys)?")
        print("     Klucz utworzony bez wskazania bucketa NIE ma do niego dostepu.")
        print("  3. Czy nazwa nie ma literowki (myslnik vs podkreslnik)?")
        return 1


# ---------------------------------------------------------------- main

def main() -> int:
    ap = argparse.ArgumentParser(description="Pakuje JSON-y i wysyla do B2")
    ap.add_argument("--src", default=None,
                    help="katalog z plikami JSON (nie wymagane przy --check)")
    ap.add_argument("--group",
                    choices=["day", "month", "year", "country", "country-year"],
                    default="month",
                    help="country = jeden plik na kraj (zachowuje Twoj uklad)")
    ap.add_argument("--add-source", metavar="POLE", default=None,
                    help="dodaj do kazdego rekordu nazwe pliku, np. --add-source kraj")
    ap.add_argument("--gzip", action="store_true", help="pakuj do .ndjson.gz")
    ap.add_argument("--out", default="build", help="katalog lokalny na paczki")
    ap.add_argument("--upload", action="store_true", help="wyslij do magazynu")
    ap.add_argument("--verify", action="store_true",
                    help="po wysylce sprawdz, co faktycznie lezy w buckecie")
    ap.add_argument("--provider", choices=sorted(PROVIDERS), default=None,
                    help="preset dostawcy: tigris (bez karty), b2, r2, wasabi")
    ap.add_argument("--dry-run", action="store_true", help="tylko pokaz plan")
    ap.add_argument("--check", action="store_true",
                    help="tylko sprawdz polaczenie i uprawnienia (nic nie wysyla)")
    ap.add_argument("--init-env", action="store_true",
                    help="utworz plik .env w katalogu glownym projektu")
    ap.add_argument("--set-keys", action="store_true",
                    help="wpisz klucze do .env interaktywnie (bez Notatnika)")
    ap.add_argument("--version", action="store_true",
                    help="pokaz wersje skryptu i wyjdz")
    ap.add_argument("--raw", action="store_true",
                    help="wyslij pliki 1:1, bez pakowania i bez zmiany nazw")
    ap.add_argument("--force", action="store_true",
                    help="wyslij wszystko, nawet pliki wygladajace na sekrety")
    ap.add_argument("--prefix", default="mecze",
                    help="folder w bucketcie dla --raw (domyslnie: mecze)")
    ap.add_argument("--inspect", action="store_true",
                    help="pokaz strukture plikow zrodlowych (format, pola, daty)")
    ap.add_argument("--limit", type=int, default=5,
                    help="ile plikow pokazac w --inspect (0 = wszystkie)")
    ap.add_argument("--buckets", action="store_true",
                    help="diagnostyka: pokaz buckety widoczne dla klucza i sprawdz dostep")
    args = ap.parse_args()

    if args.init_env:
        return init_env(args.provider)
    if args.set_keys:
        return set_keys(args.provider)
    if args.buckets:
        return list_buckets(args.provider)
    if args.version:
        print(f"pack-and-upload.py wersja {VERSION}")
        return 0
    if args.inspect:
        if not args.src:
            sys.exit("BLAD: --inspect wymaga --src <katalog>")
        return inspect_source(Path(args.src), args.limit)
    if args.raw:
        if not args.src:
            sys.exit("BLAD: --raw wymaga --src <katalog>")
        return run_raw(args)

    # --- tryb --check: diagnoza konfiguracji ---
    if args.check:
        print("Konfiguracja:")
        if not DOTENV_INSTALLED:
            print("  plik .env:   POMINIETY — brak biblioteki python-dotenv")
            print("              Zainstaluj: pip install python-dotenv")
            print("              (albo ustaw zmienne w terminalu, patrz README)")
        elif DOTENV_PATH:
            print(f"  plik .env:   {DOTENV_PATH}")
        else:
            print("  plik .env:   NIE ZNALEZIONY (szukalem od biezacego katalogu w gore)")
            print(f"              Utworz plik '.env' w katalogu: {os.getcwd()}")
            print("              obok .env.example (nazwa dokladnie '.env', bez .txt)")
        for var, shown, secret in (
            ("S3_KEY_ID", env_first("S3_KEY_ID", "B2_KEY_ID"), True),
            ("S3_APP_KEY", env_first("S3_APP_KEY", "B2_APP_KEY"), True),
            ("S3_BUCKET", env_first("S3_BUCKET", "B2_BUCKET"), False),
        ):
            if shown:
                if secret and len(shown) > 8:
                    shown = shown[:4] + "..." + shown[-2:]
                print(f"  {var:<12} {shown}")

        client, bucket = make_s3_client(args.provider)
        print(f"  endpoint:    {client.meta.endpoint_url}")
        print(f"  region:      {client.meta.region_name}")
        print(f"  bucket:      {bucket}")
        print("\nTest polaczenia (listowanie obiektow)...")
        try:
            resp = client.list_objects_v2(Bucket=bucket, MaxKeys=5)
            n = resp.get("KeyCount", 0)
            print(f"  ✅ OK — polaczenie i uprawnienia dzialaja. "
                  f"Obiektow widocznych: {n if n else '0 (bucket pusty)'}")
            for obj in resp.get("Contents", []):
                print(f"     {obj['Key']}")
            return 0
        except Exception as exc:  # noqa: BLE001
            print(f"  ❌ BLAD: {explain_error(exc)}")
            return 1

    if not args.src:
        sys.exit("BLAD: podaj --src <katalog> albo uzyj --check")

    src = Path(args.src)
    if not src.is_dir():
        sys.exit(f"BLAD: katalog '{src}' nie istnieje")

    out_root = Path(args.out)
    bundles = build_bundles(src, args.group, args.add_source, args.force)

    if not bundles:
        sys.exit("BLAD: nie znalazlem zadnych rekordow JSON w katalogu")

    total_records = sum(len(v) for v in bundles.values())
    print(f"Znaleziono {total_records} rekordow w {len(bundles)} paczkach "
          f"(grupowanie: {args.group})")

    entries: list[dict] = []
    total_bytes = 0

    for prefix, records in sorted(bundles.items()):
        ext = ".ndjson.gz" if args.gzip else ".ndjson"
        parts = prefix.removeprefix("mecze/").split("/")

        if args.group == "country":
            # mecze/Anglia.ndjson.gz  (bez zbednego podkatalogu)
            name = parts[0]
            local = out_root / "mecze" / f"{name}{ext}"
            key = f"mecze/{name}{ext}"
        else:
            # 2024/01 -> 2024-01 ; 2024/01/15 -> 2024-01-15 ; Anglia/2024 -> Anglia-2024
            name = "-".join(parts)
            local = out_root / prefix / f"{name}{ext}"
            key = f"{prefix}/{name}{ext}"

        if args.gzip:
            size = write_gzip_ndjson(records, local)
        else:
            local.parent.mkdir(parents=True, exist_ok=True)
            with local.open("w", encoding="utf-8") as fh:
                for rec in records:
                    fh.write(json.dumps(rec, ensure_ascii=False, separators=(",", ":")) + "\n")
            size = local.stat().st_size

        total_bytes += size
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

    client, bucket = make_s3_client(args.provider)
    print(f"\nWysylam do s3://{bucket} ...")

    failed = 0
    for entry in entries:
        try:
            upload_file(client, bucket, Path(entry["local"]), entry["key"])
            print(f"  ✅ {entry['key']}")
        except Exception as exc:  # noqa: BLE001 - pokazujemy przyczyne
            failed += 1
            print(f"  ❌ {entry['key']}")
            print(f"     {explain_error(exc)}")

    try:
        upload_file(client, bucket, manifest_path, "_manifest.json")
        print("  ✅ _manifest.json")
    except Exception as exc:  # noqa: BLE001
        failed += 1
        print(f"  ❌ _manifest.json\n     {explain_error(exc)}")

    if failed:
        print(f"\n⚠️  {failed} plik(ow) nie zostalo wyslanych. Patrz podpowiedzi wyzej.")
        return 1

    if args.verify:
        print("\nWeryfikacja — co lezy w buckecie pod 'mecze/':")
        try:
            paginator = client.get_paginator("list_objects_v2")
            count = 0
            total = 0
            for page in paginator.paginate(Bucket=bucket, Prefix="mecze/"):
                for obj in page.get("Contents", []):
                    count += 1
                    total += obj["Size"]
                    print(f"  {obj['Key']:<45} {obj['Size'] / 1024 / 1024:>7.2f} MB")
            print(f"\nRazem w chmurze: {count} plikow, {total / 1024 / 1024:.2f} MB")
        except Exception as exc:  # noqa: BLE001 - chcemy pokazac powod
            print(f"  UWAGA: nie udalo sie zweryfikowac ({exc}). "
                  f"Sprawdz uprawnienie ListBucket dla klucza.")

    print("\nGotowe.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
