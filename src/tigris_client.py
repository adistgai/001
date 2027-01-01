"""Klient Tigris Storage (S3-compatible) dla archiwum meczów DAWID.

Zasady (patrz też .claude/skills/tigris-match-archive/SKILL.md):
- Kod jest w repozytorium, dane JSON wyłącznie w Tigris Storage.
- Sekretów nigdy nie wypisujemy (raporty pokazują tylko "set/missing").
- ``--config-check`` nie wymaga sieci ani pakietu boto3.
- ``--check`` wykonuje kolejno: list_buckets -> head_bucket ->
  list_objects_v2 -> (opcjonalnie) pobranie i sparsowanie jednego pliku JSON.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REQUIRED_ENV = (
    "TIGRIS_ENDPOINT",
    "TIGRIS_REGION",
    "TIGRIS_ACCESS_KEY_ID",
    "TIGRIS_SECRET_ACCESS_KEY",
    "TIGRIS_BUCKET",
)
OPTIONAL_ENV = ("TIGRIS_PREFIX",)


# ---------------------------------------------------------------------------
# Konfiguracja (.env + zmienne środowiskowe)
# ---------------------------------------------------------------------------


def load_dotenv(path: str | Path = ".env", *, environ: dict[str, str] | None = None) -> dict[str, str]:
    """Wczytaj prosty plik .env (KEY=VALUE), bez nadpisywania środowiska.

    Zwraca dict faktycznie ustawionych kluczy. Brak pliku to nie błąd.
    Nie używamy python-dotenv, żeby nie dokładać zależności do startowego repo.
    """
    env = os.environ if environ is None else environ
    dotenv_path = Path(path)
    loaded: dict[str, str] = {}
    if not dotenv_path.is_file():
        return loaded
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in env:
            env[key] = value
            loaded[key] = value
    return loaded


@dataclass(frozen=True)
class TigrisSettings:
    endpoint: str
    region: str
    access_key_id: str
    secret_access_key: str
    bucket: str
    prefix: str = ""

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> TigrisSettings:
        env = os.environ if environ is None else environ
        values = {name: (env.get(name) or "").strip() for name in REQUIRED_ENV + OPTIONAL_ENV}

        missing = [name for name in REQUIRED_ENV if not values[name]]
        if missing:
            raise MissingConfigError(missing)
        # Normalizacja prefiksu: bez wiodącego "/" (klucz S3 z "/" na początku
        # byłby innym kluczem niż zakładamy w konwencjach archiwum).
        prefix = values.get("TIGRIS_PREFIX", "").lstrip("/")
        return cls(
            endpoint=values["TIGRIS_ENDPOINT"].rstrip("/"),
            region=values["TIGRIS_REGION"],
            access_key_id=values["TIGRIS_ACCESS_KEY_ID"],
            secret_access_key=values["TIGRIS_SECRET_ACCESS_KEY"],
            bucket=values["TIGRIS_BUCKET"],
            prefix=prefix,
        )

    def missing(self) -> list[str]:
        present = {
            "TIGRIS_ENDPOINT": self.endpoint,
            "TIGRIS_REGION": self.region,
            "TIGRIS_ACCESS_KEY_ID": self.access_key_id,
            "TIGRIS_SECRET_ACCESS_KEY": self.secret_access_key,
            "TIGRIS_BUCKET": self.bucket,
        }
        return [name for name in REQUIRED_ENV if not present[name]]

    def masked_summary(self) -> dict[str, str]:
        """Podsumowanie bezpieczne do wypisania: sekrety tylko jako set/missing."""
        return {
            "TIGRIS_ENDPOINT": self.endpoint or "(missing)",
            "TIGRIS_REGION": self.region or "(missing)",
            "TIGRIS_ACCESS_KEY_ID": "set" if self.access_key_id else "missing",
            "TIGRIS_SECRET_ACCESS_KEY": "set" if self.secret_access_key else "missing",
            "TIGRIS_BUCKET": self.bucket or "(missing)",
            "TIGRIS_PREFIX": self.prefix or "(empty)",
        }

    def __repr__(self) -> str:  # nigdy nie wyciekaj sekretów przez repr/logi
        summary = self.masked_summary()
        inner = ", ".join(f"{k}={v!r}" for k, v in summary.items())
        return f"TigrisSettings({inner})"


class MissingConfigError(ValueError):
    def __init__(self, missing: Sequence[str]):
        self.missing = list(missing)
        super().__init__(
            "Brak wymaganych zmiennych środowiskowych: " + ", ".join(self.missing)
        )


def format_config_report(settings_or_missing: TigrisSettings | Sequence[str]) -> str:
    lines = ["Konfiguracja Tigris:"]
    if isinstance(settings_or_missing, TigrisSettings):
        for key, value in settings_or_missing.masked_summary().items():
            lines.append(f"  {key}: {value}")
        missing = settings_or_missing.missing()
    else:
        missing = list(settings_or_missing)
        for key in REQUIRED_ENV:
            lines.append(f"  {key}: {'missing' if key in missing else 'set'}")
        for key in OPTIONAL_ENV:
            lines.append(f"  {key}: (opcjonalna)")
    if missing:
        lines.append("BRAKUJĄCE: " + ", ".join(missing))
        lines.append("OK: False")
    else:
        lines.append("OK: True")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Klient S3 (boto3 importowany leniwie)
# ---------------------------------------------------------------------------


def build_s3_client(settings: TigrisSettings):
    """Zbuduj klienta S3 dla endpointu Tigris. Wymaga zainstalowanego boto3."""
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:  # pragma: no cover - zależy od środowiska
        raise RuntimeError(
            "Brak pakietu boto3. Zainstaluj zależności: pip install -r requirements.txt"
        ) from exc

    config = Config(
        signature_version="s3v4",
        retries={"max_attempts": 3, "mode": "standard"},
    )
    return boto3.client(
        "s3",
        endpoint_url=settings.endpoint,
        region_name=settings.region or "auto",
        aws_access_key_id=settings.access_key_id,
        aws_secret_access_key=settings.secret_access_key,
        config=config,
    )


# ---------------------------------------------------------------------------
# Diagnostyka połączenia
# ---------------------------------------------------------------------------


@dataclass
class CheckStep:
    name: str
    ok: bool
    detail: str = ""
    duration_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "detail": self.detail,
            "duration_ms": self.duration_ms,
        }


@dataclass
class HealthReport:
    bucket: str
    prefix: str
    steps: list[CheckStep] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(step.ok for step in self.steps)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "bucket": self.bucket,
            "prefix": self.prefix,
            "steps": [s.to_dict() for s in self.steps],
        }

    def format_text(self) -> str:
        lines = [
            "Diagnostyka Tigris:",
            f"  bucket: {self.bucket}",
            f"  prefix: {self.prefix or '(empty)'}",
        ]
        for step in self.steps:
            status = "OK" if step.ok else "FAIL"
            duration = f" ({step.duration_ms} ms)" if step.duration_ms is not None else ""
            detail = f" — {step.detail}" if step.detail else ""
            lines.append(f"  [{status}] {step.name}{duration}{detail}")
        lines.append(f"OK: {self.ok}")
        return "\n".join(lines)


def _redact(text: str, settings: TigrisSettings) -> str:
    """Usuń sekrety z komunikatu błędu, gdyby boto3 je przypadkiem zwrócił."""
    redacted = text
    for secret in (settings.secret_access_key, settings.access_key_id):
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def _summarize_json(payload: Any) -> str:
    if isinstance(payload, list):
        return f"JSON list, records={len(payload)}"
    if isinstance(payload, dict):
        keys = ", ".join(str(k) for k in list(payload.keys())[:10])
        suffix = ", ..." if len(payload) > 10 else ""
        return f"JSON object, keys=[{keys}{suffix}]"
    return f"JSON {type(payload).__name__}"


def check_connection(
    settings: TigrisSettings,
    *,
    client: Any = None,
    sample_key: str | None = None,
    list_limit: int = 5,
) -> HealthReport:
    """Wykonaj kroki diagnostyczne. ``client`` można wstrzyknąć w testach (bez sieci)."""
    if client is None:
        client = build_s3_client(settings)

    report = HealthReport(bucket=settings.bucket, prefix=settings.prefix)

    def run(name: str, fn) -> bool:
        started = time.monotonic()
        try:
            detail = fn() or ""
        except Exception as exc:  # noqa: BLE001 — diagnostyka: raportujemy każdy błąd kroku, nie wywalamy stacka
            duration_ms = int((time.monotonic() - started) * 1000)
            report.steps.append(
                CheckStep(name, False, _redact(f"{type(exc).__name__}: {exc}", settings), duration_ms)
            )
            return False
        duration_ms = int((time.monotonic() - started) * 1000)
        report.steps.append(CheckStep(name, True, _redact(detail, settings), duration_ms))
        return True

    def _list_buckets() -> str:
        response = client.list_buckets()
        buckets = [b.get("Name", "") for b in response.get("Buckets", []) if isinstance(b, Mapping)]
        found = settings.bucket in buckets
        return f"buckets_visible={len(buckets)}, bucket_present={found}"

    if not run("list_buckets", _list_buckets):
        return report
    if not run("head_bucket", lambda: _head_bucket(client, settings)):
        return report
    if not run("list_objects_v2", lambda: _list_objects(client, settings, list_limit=list_limit)):
        return report

    if sample_key:
        def _sample() -> str:
            payload = get_json(client, settings.bucket, sample_key)
            return f"key={sample_key}; {_summarize_json(payload)}"

        run("get_sample_json", _sample)

    return report


def _head_bucket(client: Any, settings: TigrisSettings) -> str:
    client.head_bucket(Bucket=settings.bucket)
    return f"bucket={settings.bucket} accessible"


def _list_objects(client: Any, settings: TigrisSettings, *, list_limit: int = 5) -> str:
    response = client.list_objects_v2(
        Bucket=settings.bucket,
        Prefix=settings.prefix,
        MaxKeys=list_limit,
    )
    contents = response.get("Contents", []) or []
    return f"prefix={settings.prefix or '(empty)'}, returned={len(contents)}, truncated={bool(response.get('IsTruncated'))}"


# ---------------------------------------------------------------------------
# Pomocnicze operacje na archiwum (użyte potem przez loader/normalizację)
# ---------------------------------------------------------------------------


def list_keys(client: Any, bucket: str, prefix: str = "", *, max_keys: int = 1000) -> list[str]:
    keys: list[str] = []
    paginator = client.get_paginator("list_objects_v2") if hasattr(client, "get_paginator") else None
    if paginator is not None:
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            keys.extend(obj["Key"] for obj in page.get("Contents", []) or [])
    else:  # prosty klient/stub bez paginatora
        response = client.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=max_keys)
        keys.extend(obj["Key"] for obj in response.get("Contents", []) or [])
    return keys


def list_object_infos(client: Any, bucket: str, prefix: str = "") -> list[dict[str, Any]]:
    """Listuj obiekty z metadanymi (klucz, rozmiar, data modyfikacji) — bez pobierania treści.

    Normalizacja do dictów ``{"key", "size", "last_modified", "type"}``;
    ``last_modified`` zawsze jako string ISO 8601 (lub ``None``).
    """
    raw_objects: list[Mapping[str, Any]] = []
    paginator = client.get_paginator("list_objects_v2") if hasattr(client, "get_paginator") else None
    if paginator is not None:
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            raw_objects.extend(page.get("Contents", []) or [])
    else:  # prosty klient/stub bez paginatora
        response = client.list_objects_v2(Bucket=bucket, Prefix=prefix)
        raw_objects.extend(response.get("Contents", []) or [])

    infos: list[dict[str, Any]] = []
    for obj in raw_objects:
        modified = obj.get("LastModified")
        if hasattr(modified, "isoformat"):
            modified_text: str | None = modified.isoformat().replace("+00:00", "Z")
        elif modified is None:
            modified_text = None
        else:
            modified_text = str(modified)
        infos.append(
            {
                "key": str(obj.get("Key", "")),
                "size": int(obj.get("Size", 0) or 0),
                "last_modified": modified_text,
                "type": obj.get("Type"),
            }
        )
    return infos


def head_object_info(client: Any, bucket: str, key: str) -> dict[str, Any]:
    """Powierzchniowe metadane jednego obiektu (bez pobierania treści)."""
    response = client.head_object(Bucket=bucket, Key=key)
    modified = response.get("LastModified")
    if hasattr(modified, "isoformat"):
        modified_text: str | None = modified.isoformat().replace("+00:00", "Z")
    elif modified is None:
        modified_text = None
    else:
        modified_text = str(modified)
    return {
        "key": key,
        "size": int(response.get("ContentLength", 0) or 0),
        "last_modified": modified_text,
        "content_type": response.get("ContentType"),
        "type": response.get("StorageClass") or response.get("Type"),
    }


def get_object_bytes(client: Any, bucket: str, key: str) -> bytes:
    """Pobierz surowe bajty obiektu (np. do hasha SHA-256 przed parsowaniem)."""
    response = client.get_object(Bucket=bucket, Key=key)
    body = response["Body"]
    raw = body.read() if hasattr(body, "read") else body
    if isinstance(raw, str):
        return raw.encode("utf-8")
    return bytes(raw)


def get_json(client: Any, bucket: str, key: str) -> Any:
    return json.loads(get_object_bytes(client, bucket, key).decode("utf-8"))


def put_json(client: Any, bucket: str, key: str, payload: Any) -> None:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    client.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/json")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _try_settings(*, use_dotenv: bool = True) -> tuple[TigrisSettings | None, list[str]]:
    if use_dotenv:
        load_dotenv()
    try:
        return TigrisSettings.from_env(), []
    except MissingConfigError as exc:
        return None, exc.missing


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="src.tigris_client",
        description="Diagnostyka połączenia z Tigris Storage (archiwum meczów DAWID).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--config-check",
        action="store_true",
        help="Sprawdź tylko kompletność konfiguracji (bez sieci i bez boto3).",
    )
    group.add_argument(
        "--check",
        action="store_true",
        help="Sprawdź połączenie: list_buckets -> head_bucket -> list_objects_v2 -> próbka JSON.",
    )
    parser.add_argument(
        "--sample-key",
        default=None,
        help='Opcjonalny klucz istniejącego pliku JSON do pobrania, np. "matches/PL/2025/results.json".',
    )
    parser.add_argument(
        "--no-dotenv",
        action="store_true",
        help="Nie wczytuj pliku .env (używaj wyłącznie zmiennych środowiskowych).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Wypisz raport diagnostyczny jako JSON.",
    )
    args = parser.parse_args(argv)

    settings, missing = _try_settings(use_dotenv=not args.no_dotenv)

    if args.config_check:
        if args.json_output:
            if settings is None:
                print(json.dumps({"ok": False, "missing": missing}, ensure_ascii=False))
            else:
                print(
                    json.dumps(
                        {"ok": True, "config": settings.masked_summary(), "missing": []},
                        ensure_ascii=False,
                        indent=2,
                    )
                )
        else:
            print(format_config_report(settings if settings is not None else missing))
        return 0 if settings is not None else 2

    # --check
    if settings is None:
        print(format_config_report(missing), file=sys.stderr)
        return 2

    sample_key = (args.sample_key or "").strip() or None
    try:
        report = check_connection(settings, sample_key=sample_key)
    except RuntimeError as exc:
        print(f"FAIL — {exc}", file=sys.stderr)
        return 1

    if args.json_output:
        data = report.to_dict()
        if sample_key:
            data["sample_key"] = sample_key
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(report.format_text())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
