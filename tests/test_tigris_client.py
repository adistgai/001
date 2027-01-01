"""Testy konfiguracji i diagnostyki Tigris — bez sieci i bez prawdziwych sekretów."""

import io
import json

import pytest

from src.tigris_client import (
    CheckStep,
    HealthReport,
    MissingConfigError,
    TigrisSettings,
    check_connection,
    format_config_report,
    get_json,
    list_keys,
    load_dotenv,
    main,
    put_json,
)

GOOD_ENV = {
    "TIGRIS_ENDPOINT": "https://t3.storage.example.test",
    "TIGRIS_REGION": "auto",
    "TIGRIS_ACCESS_KEY_ID": "test-access-key-id",
    "TIGRIS_SECRET_ACCESS_KEY": "test-secret-access-key",
    "TIGRIS_BUCKET": "dawid-matches-test",
    "TIGRIS_PREFIX": "matches/",
}


def good_settings(**overrides) -> TigrisSettings:
    env = {**GOOD_ENV, **overrides}
    return TigrisSettings.from_env(env)


class FakeS3Client:
    """Minimalny stub S3: tylko metody używane przez klienta DAWID."""

    def __init__(self, *, buckets=("dawid-matches-test",), objects=None, sample=None, fail_head=False):
        self._buckets = list(buckets)
        self._objects = objects or {}
        self._sample = sample if sample is not None else []
        self.fail_head = fail_head
        self.put_calls = []

    def list_buckets(self):
        return {"Buckets": [{"Name": name} for name in self._buckets]}

    def head_bucket(self, *, Bucket):
        if self.fail_head:
            raise RuntimeError("404 Not Found")
        assert Bucket == "dawid-matches-test"
        return {}

    def list_objects_v2(self, *, Bucket, Prefix="", MaxKeys=None):
        contents = [
            {"Key": key}
            for key in self._objects
            if key.startswith(Prefix)
        ]
        if MaxKeys is not None:
            contents = contents[:MaxKeys]
        return {"Contents": contents, "IsTruncated": False}

    def get_object(self, *, Bucket, Key):
        payload = self._objects[Key]
        return {"Body": io.BytesIO(json.dumps(payload).encode("utf-8"))}

    def put_object(self, *, Bucket, Key, Body, ContentType=None):
        self.put_calls.append((Bucket, Key, Body, ContentType))
        return {}


# --- Konfiguracja: komplet / braki / normalizacja --------------------------


def test_settings_from_complete_env():
    settings = TigrisSettings.from_env(GOOD_ENV)
    assert settings.bucket == "dawid-matches-test"
    assert settings.prefix == "matches/"
    assert settings.missing() == []


def test_settings_missing_required_raises_with_field_names_only():
    env = {k: v for k, v in GOOD_ENV.items() if k != "TIGRIS_SECRET_ACCESS_KEY"}
    with pytest.raises(MissingConfigError) as excinfo:
        TigrisSettings.from_env(env)
    assert excinfo.value.missing == ["TIGRIS_SECRET_ACCESS_KEY"]
    # Nazwa zmiennej tak, ale wartość sekretu nigdy nie występuje w komunikacie.
    assert "test-secret" not in str(excinfo.value)


def test_endpoint_and_prefix_normalization():
    settings = good_settings(
        TIGRIS_ENDPOINT="https://t3.storage.example.test/",
        TIGRIS_PREFIX="/matches/PL/",
    )
    assert settings.endpoint == "https://t3.storage.example.test"
    assert settings.prefix == "matches/PL/"


def test_prefix_is_optional():
    env = {k: v for k, v in GOOD_ENV.items() if k != "TIGRIS_PREFIX"}
    assert TigrisSettings.from_env(env).prefix == ""


# --- Bezpieczeństwo raportów ------------------------------------------------


def test_secrets_never_appear_in_reports():
    settings = good_settings()
    assert GOOD_ENV["TIGRIS_ACCESS_KEY_ID"] not in repr(settings)
    assert GOOD_ENV["TIGRIS_SECRET_ACCESS_KEY"] not in repr(settings)
    report_text = format_config_report(settings)
    assert GOOD_ENV["TIGRIS_ACCESS_KEY_ID"] not in report_text
    assert GOOD_ENV["TIGRIS_SECRET_ACCESS_KEY"] not in report_text
    assert "set" in report_text  # pokazujemy tylko fakt ustawienia


def test_config_report_lists_missing_without_values():
    text = format_config_report(["TIGRIS_BUCKET"])
    assert "TIGRIS_BUCKET: missing" in text
    assert "OK: False" in text


# --- .env -------------------------------------------------------------------


def test_load_dotenv_does_not_override_existing_env(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "TIGRIS_BUCKET=from-dotenv\nTIGRIS_REGION=auto\n# komentarz\n\n",
        encoding="utf-8",
    )
    environ = {"TIGRIS_BUCKET": "already-set"}
    loaded = load_dotenv(dotenv, environ=environ)
    assert environ["TIGRIS_BUCKET"] == "already-set"
    assert loaded == {"TIGRIS_REGION": "auto"}


def test_load_dotenv_missing_file_is_noop(tmp_path):
    assert load_dotenv(tmp_path / "brak.env", environ={}) == {}


# --- Diagnostyka połączenia (fake client, zero sieci) ------------------------


def test_check_connection_success_without_sample():
    client = FakeS3Client(objects={"matches/PL/2025/results.json": []})
    report = check_connection(good_settings(), client=client)
    assert report.ok
    assert [s.name for s in report.steps] == ["list_buckets", "head_bucket", "list_objects_v2"]
    assert report.to_dict()["ok"] is True


def test_check_connection_with_sample_key_parses_json_list():
    sample = [{"match_id": 1}, {"match_id": 2}]
    client = FakeS3Client(objects={"matches/PL/2025/results.json": sample})
    report = check_connection(
        good_settings(),
        client=client,
        sample_key="matches/PL/2025/results.json",
    )
    assert report.ok
    last = report.steps[-1]
    assert last.name == "get_sample_json"
    assert "records=2" in last.detail


def test_check_connection_stops_when_bucket_unreachable():
    client = FakeS3Client(fail_head=True)
    report = check_connection(good_settings(), client=client)
    assert not report.ok
    assert [s.name for s in report.steps] == ["list_buckets", "head_bucket"]
    assert report.steps[-1].ok is False
    assert "404" in report.steps[-1].detail


def test_check_connection_redacts_secret_from_error_details():
    class LeakyClient(FakeS3Client):
        def head_bucket(self, *, Bucket):
            raise RuntimeError(f"bad credentials {GOOD_ENV['TIGRIS_SECRET_ACCESS_KEY']}")

    report = check_connection(good_settings(), client=LeakyClient())
    assert GOOD_ENV["TIGRIS_SECRET_ACCESS_KEY"] not in report.format_text()
    assert "***" in report.steps[-1].detail


def test_health_report_ok_requires_all_steps():
    report = HealthReport(bucket="b", prefix="")
    report.steps.append(CheckStep("x", True))
    assert report.ok
    report.steps.append(CheckStep("y", False, "boom"))
    assert not report.ok


# --- Operacje pomocnicze -----------------------------------------------------


def test_get_and_put_json_roundtrip_via_stub():
    client = FakeS3Client()
    put_json(client, "dawid-matches-test", "matches/PL/2025/results.json", [{"a": 1}])
    bucket, key, body, content_type = client.put_calls[0]
    assert (bucket, key) == ("dawid-matches-test", "matches/PL/2025/results.json")
    assert content_type == "application/json"
    assert json.loads(body.decode("utf-8")) == [{"a": 1}]

    client._objects[key] = [{"a": 1}]
    assert get_json(client, bucket, key) == [{"a": 1}]


def test_list_keys_uses_prefix():
    client = FakeS3Client(objects={"matches/a.json": [], "odds/b.json": []})
    assert list_keys(client, "dawid-matches-test", "matches/") == ["matches/a.json"]


# --- CLI: --config-check (bez sieci) ----------------------------------------


def test_cli_config_check_ok(monkeypatch, capsys):
    for key, value in GOOD_ENV.items():
        monkeypatch.setenv(key, value)
    exit_code = main(["--config-check", "--no-dotenv"])
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "OK: True" in out
    assert GOOD_ENV["TIGRIS_SECRET_ACCESS_KEY"] not in out


def test_cli_config_check_json_output(monkeypatch, capsys):
    for key, value in GOOD_ENV.items():
        monkeypatch.setenv(key, value)
    assert main(["--config-check", "--no-dotenv", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["config"]["TIGRIS_SECRET_ACCESS_KEY"] == "set"
    assert GOOD_ENV["TIGRIS_SECRET_ACCESS_KEY"] not in json.dumps(payload)


def test_cli_config_check_missing_returns_2(monkeypatch, capsys):
    for key in GOOD_ENV:
        monkeypatch.delenv(key, raising=False)
    exit_code = main(["--config-check", "--no-dotenv"])
    out = capsys.readouterr().out
    assert exit_code == 2
    assert "TIGRIS_ENDPOINT" in out
    assert "OK: False" in out
