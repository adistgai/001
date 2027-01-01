"""Analizy rozkładów z warstwy normalized/v1 (etap 3 planu DAWID).

Czyta wyłącznie pliki ``normalized/v1/<kraj>.json`` (envelope loadera) i liczy
agregaty per kraj oraz per liga na rekordach kanonicznych. Domyślnie pomija
kopie oznaczone ``duplicate=true`` (jeden mecz liczony raz); ``--include-duplicates``
włącza wszystkie rekordy. Źródła w ``normalized/v1`` są tylko odczytywane.

Metryki (tylko pola pojedynczego rekordu): wyniki 1X2 dla HT i FT, średnie gole,
rozkład sumy goli FT, BTTS, over/under, czyste konta, macierz HT→FT, kompletność
strzelców i strzelcy tylko na meczach z kompletną listą, pokrycie/marża/devig
kursów ``be_odds`` oraz pokrycie ``be_odds_by_book``.

Przykłady::

    python -m src.analyses --country poland --country england
    python -m src.analyses --all-countries --include-duplicates --json

Kody wyjścia: 0 = OK, 1 = błąd pobrania kraju, 2 = brak konfiguracji.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from src.league_levels import level_for_league, level_label
from src.tigris_client import (
    MissingConfigError,
    build_s3_client,
    format_config_report,
    get_json,
    list_object_infos,
    load_dotenv,
)

NORMALIZED_PREFIX = "normalized/v1/"
ANALYSES_VERSION = "v1"


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _pct(numerator: float, denominator: float) -> float:
    return round(100.0 * numerator / denominator, 1) if denominator else 0.0


def _mean(values: Sequence[float]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def _result_1x2(home: Any, away: Any) -> str | None:
    if not _is_int(home) or not _is_int(away):
        return None
    if home > away:
        return "1"
    if home < away:
        return "2"
    return "X"


def _played(records: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        r
        for r in records
        if _is_int(r.get("ft_home")) and _is_int(r.get("ft_away"))
    ]


def analyze_records(records: Sequence[Mapping[str, Any]], *, include_duplicates: bool = False) -> dict[str, Any]:
    """Agregaty dla listy rekordów kanonicznych (jeden kraj albo jedna liga)."""
    used = list(records) if include_duplicates else [r for r in records if not r.get("duplicate")]
    played = _played(used)
    with_ht = [r for r in played if _is_int(r.get("ht_home")) and _is_int(r.get("ht_away"))]
    n_played = len(played)

    ft_outcome: Counter[str] = Counter()
    ht_outcome: Counter[str] = Counter()
    total_dist: Counter[str] = Counter()
    htft: Counter[str] = Counter()
    for r in played:
        res_ft = r.get("result_ft") or _result_1x2(r.get("ft_home"), r.get("ft_away"))
        if res_ft:
            ft_outcome[str(res_ft)] += 1
        total = int(r["ft_home"]) + int(r["ft_away"])
        total_dist[str(min(total, 6)) + ("+" if total >= 6 else "")] += 1
    for r in with_ht:
        res_ht = r.get("result_ht") or _result_1x2(r.get("ht_home"), r.get("ht_away"))
        res_ft = r.get("result_ft") or _result_1x2(r.get("ft_home"), r.get("ft_away"))
        if res_ht:
            ht_outcome[str(res_ht)] += 1
        if res_ht and res_ft:
            htft[f"{res_ht}->{res_ft}"] += 1

    def _frac(items: Sequence[Mapping[str, Any]], predicate: Any) -> float:
        return _pct(sum(1 for r in items if predicate(r)), len(items))

    completeness: Counter[str] = Counter(str(r.get("scorers_completeness") or "missing") for r in used)
    exact_played = [r for r in played if r.get("scorers_completeness") == "exact"]
    scorer_counter: Counter[str] = Counter()
    goal_entries = 0
    for r in exact_played:
        for goal in r.get("goals") or []:
            if isinstance(goal, Mapping):
                goal_entries += 1
                player = goal.get("player")
                if isinstance(player, str) and player:
                    scorer_counter[player] += 1

    overrounds: list[float] = []
    devig_sums = [0.0, 0.0, 0.0]
    odds_complete = 0
    by_book_matches = 0
    for r in played:
        group = r.get("be_odds")
        if isinstance(group, Mapping):
            home, draw, away = group.get("home"), group.get("draw"), group.get("away")
            if all(_is_number(v) and float(v) > 1.0 for v in (home, draw, away)):
                inv = [1.0 / float(home), 1.0 / float(draw), 1.0 / float(away)]
                total_inv = sum(inv)
                odds_complete += 1
                overrounds.append(total_inv - 1.0)
                for i, value in enumerate(inv):
                    devig_sums[i] += value / total_inv
        by_book = r.get("be_odds_by_book")
        if isinstance(by_book, list) and by_book:
            by_book_matches += 1

    n_ht = len(with_ht)
    return {
        "records_used": len(used),
        "records_played": n_played,
        "records_unplayed": len(used) - n_played,
        "ft_1_count": ft_outcome.get("1", 0),
        "ft_x_count": ft_outcome.get("X", 0),
        "ft_2_count": ft_outcome.get("2", 0),
        "ft_1_pct": _pct(ft_outcome.get("1", 0), n_played),
        "ft_x_pct": _pct(ft_outcome.get("X", 0), n_played),
        "ft_2_pct": _pct(ft_outcome.get("2", 0), n_played),
        "ht_1_pct": _pct(ht_outcome.get("1", 0), n_ht),
        "ht_x_pct": _pct(ht_outcome.get("X", 0), n_ht),
        "ht_2_pct": _pct(ht_outcome.get("2", 0), n_ht),
        "avg_ft_home": _mean([float(r["ft_home"]) for r in played]),
        "avg_ft_away": _mean([float(r["ft_away"]) for r in played]),
        "avg_total_ft": _mean([float(r["ft_home"]) + float(r["ft_away"]) for r in played]),
        "avg_ht_home": _mean([float(r["ht_home"]) for r in with_ht]),
        "avg_ht_away": _mean([float(r["ht_away"]) for r in with_ht]),
        "total_goals_dist": {key: total_dist.get(key, 0) for key in ("0", "1", "2", "3", "4", "5", "6+")},
        "btts_pct": _frac(played, lambda r: bool(r.get("btts_ft"))),
        "over15_pct": _frac(played, lambda r: int(r["ft_home"]) + int(r["ft_away"]) > 1),
        "over25_pct": _frac(played, lambda r: int(r["ft_home"]) + int(r["ft_away"]) > 2),
        "over35_pct": _frac(played, lambda r: int(r["ft_home"]) + int(r["ft_away"]) > 3),
        "clean_home_pct": _frac(played, lambda r: r.get("ft_away") == 0),
        "clean_away_pct": _frac(played, lambda r: r.get("ft_home") == 0),
        "htft_matrix": dict(sorted(htft.items())),
        "scorers_completeness": dict(sorted(completeness.items())),
        "scorers_exact": {
            "matches": len(exact_played),
            "goal_entries": goal_entries,
            "distinct_players": len(scorer_counter),
            "top": [{"player": name, "goals": count} for name, count in scorer_counter.most_common(10)],
        },
        "odds_be": {
            "complete_triples": odds_complete,
            "coverage_pct_of_played": _pct(odds_complete, n_played),
            "mean_overround_pct": round(100.0 * sum(overrounds) / len(overrounds), 2) if overrounds else 0.0,
            "mean_devig_1_pct": _pct(devig_sums[0], odds_complete),
            "mean_devig_x_pct": _pct(devig_sums[1], odds_complete),
            "mean_devig_2_pct": _pct(devig_sums[2], odds_complete),
        },
        "by_book_matches": by_book_matches,
        "by_book_coverage_pct": _pct(by_book_matches, n_played),
    }


def analyze_payload(payload: Any, *, country_slug: str, include_duplicates: bool = False) -> dict[str, Any]:
    """Agregaty kraju (overall) i per liga z envelopu normalized/v1."""
    if not isinstance(payload, Mapping):
        raise TypeError("payload_not_an_object")
    matches = payload.get("matches")
    if not isinstance(matches, list):
        raise TypeError("matches_not_a_list")
    records = [r for r in matches if isinstance(r, Mapping)]
    by_league: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for record in records:
        league = record.get("league")
        by_league[str(league) if league else "?"].append(record)
    leagues = []
    for league_name, league_records in by_league.items():
        stats = analyze_records(league_records, include_duplicates=include_duplicates)
        leagues.append({"league": league_name, **stats})
    leagues.sort(key=lambda item: (-item["records_played"], item["league"]))

    # Poziomy ligowe z uniwersalnego buildera (src/league_levels.py).
    by_level: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for record in records:
        level = level_for_league(country_slug, record.get("league"))
        by_level[str(level) if level is not None else "unclassified"].append(record)
    levels = []
    for key in sorted(by_level, key=lambda k: (k == "unclassified", int(k) if k.isdigit() else 0)):
        stats = analyze_records(by_level[key], include_duplicates=include_duplicates)
        level_value = int(key) if key.isdigit() else None
        levels.append({"level": key, "label": level_label(level_value), **stats})

    return {
        "country_slug": country_slug,
        "source_key": payload.get("source_key"),
        "records_in_file": len(matches),
        "duplicate_marked_records": sum(1 for r in records if r.get("duplicate")),
        "overall": analyze_records(records, include_duplicates=include_duplicates),
        "leagues": leagues,
        "levels": levels,
    }


def run_analyses(
    client: Any,
    bucket: str,
    slugs: Sequence[str],
    *,
    include_duplicates: bool = False,
) -> dict[str, Any]:
    countries: list[dict[str, Any]] = []
    failures: list[str] = []
    for slug in slugs:
        key = f"{NORMALIZED_PREFIX}{slug}.json"
        try:
            payload = get_json(client, bucket, key)
            countries.append(
                analyze_payload(payload, country_slug=slug, include_duplicates=include_duplicates)
            )
        except Exception as exc:  # noqa: BLE001 — błąd jednego kraju nie zatrzymuje pozostałych
            failures.append(f"{slug}: {type(exc).__name__}: {exc}")
    return {
        "ok": not failures,
        "bucket": bucket,
        "normalized_prefix": NORMALIZED_PREFIX,
        "include_duplicates": include_duplicates,
        "analyses_version": ANALYSES_VERSION,
        "countries": countries,
        "failures": failures,
    }


def _pct_text(value: float) -> str:
    return f"{value:.1f}%"


def format_analyses_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Analizy DAWID (normalized/v1):",
        f"  bucket: {report.get('bucket')}",
        f"  include_duplicates: {report.get('include_duplicates')}",
    ]
    for country in report.get("countries", []):
        overall = country["overall"]
        slug = country["country_slug"]
        lines.append(
            f"  [{slug}] records_in_file={country['records_in_file']}, "
            f"used={overall['records_used']}, played={overall['records_played']}, "
            f"unplayed={overall['records_unplayed']}, duplicate_marked={country['duplicate_marked_records']}"
        )
        lines.append(
            f"    FT: 1={_pct_text(overall['ft_1_pct'])} ({overall['ft_1_count']}), "
            f"X={_pct_text(overall['ft_x_pct'])} ({overall['ft_x_count']}), "
            f"2={_pct_text(overall['ft_2_pct'])} ({overall['ft_2_count']})"
        )
        lines.append(
            f"    HT: 1={_pct_text(overall['ht_1_pct'])}, X={_pct_text(overall['ht_x_pct'])}, "
            f"2={_pct_text(overall['ht_2_pct'])}"
        )
        lines.append(
            f"    goals_avg: FT home={overall['avg_ft_home']}, away={overall['avg_ft_away']}, "
            f"total={overall['avg_total_ft']}; HT home={overall['avg_ht_home']}, away={overall['avg_ht_away']}"
        )
        lines.append(f"    total_goals_dist: {overall['total_goals_dist']}")
        lines.append(
            f"    BTTS={_pct_text(overall['btts_pct'])}, over1.5={_pct_text(overall['over15_pct'])}, "
            f"over2.5={_pct_text(overall['over25_pct'])}, over3.5={_pct_text(overall['over35_pct'])}, "
            f"clean_home={_pct_text(overall['clean_home_pct'])}, clean_away={_pct_text(overall['clean_away_pct'])}"
        )
        lines.append(f"    HT->FT: {overall['htft_matrix']}")
        lines.append(f"    scorers_completeness: {overall['scorers_completeness']}")
        exact = overall["scorers_exact"]
        top_text = [(item["player"], item["goals"]) for item in exact["top"]]
        lines.append(
            f"    scorers_exact: matches={exact['matches']}, goal_entries={exact['goal_entries']}, "
            f"distinct_players={exact['distinct_players']}, top={top_text}"
        )
        odds = overall["odds_be"]
        lines.append(
            f"    odds_be: complete={odds['complete_triples']} ({_pct_text(odds['coverage_pct_of_played'])} played), "
            f"mean_overround={odds['mean_overround_pct']}%, "
            f"devig 1/X/2={_pct_text(odds['mean_devig_1_pct'])}/{_pct_text(odds['mean_devig_x_pct'])}/"
            f"{_pct_text(odds['mean_devig_2_pct'])}"
        )
        lines.append(
            f"    by_book: matches={overall['by_book_matches']} ({_pct_text(overall['by_book_coverage_pct'])} played)"
        )
        lines.append("    leagues:")
        for league in country["leagues"]:
            lines.append(
                f"      [{league['league']}] played={league['records_played']}, "
                f"FT 1/X/2={_pct_text(league['ft_1_pct'])}/{_pct_text(league['ft_x_pct'])}/"
                f"{_pct_text(league['ft_2_pct'])}, avg_total={league['avg_total_ft']}, "
                f"BTTS={_pct_text(league['btts_pct'])}, over2.5={_pct_text(league['over25_pct'])}"
            )
        lines.append("    levels:")
        for level in country.get("levels", []):
            lines.append(
                f"      [{level['label']}] played={level['records_played']}, "
                f"FT 1/X/2={_pct_text(level['ft_1_pct'])}/{_pct_text(level['ft_x_pct'])}/"
                f"{_pct_text(level['ft_2_pct'])}, avg_total={level['avg_total_ft']}, "
                f"BTTS={_pct_text(level['btts_pct'])}, over2.5={_pct_text(level['over25_pct'])}"
            )
    for failure in report.get("failures", []):
        lines.append(f"[FAIL] {failure}")
    lines.append(f"OK: {report.get('ok')}")
    return "\n".join(lines)


def derive_country_slugs(client: Any, bucket: str) -> list[str]:
    infos = list_object_infos(client, bucket, NORMALIZED_PREFIX)
    slugs: list[str] = []
    for info in infos:
        key = str(info.get("key", ""))
        match = re.match(r"^normalized/v1/([a-z0-9][a-z0-9-]*)\.json$", key)
        if match:
            slugs.append(match.group(1))
    return sorted(slugs)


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
        prog="src.analyses",
        description="Analizy rozkładów z normalized/v1/<kraj>.json (tylko odczyt).",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--country", action="append", dest="countries", metavar="SLUG", help="Kraj, np. poland. Można powtarzać.")
    group.add_argument("--all-countries", action="store_true", help="Wszystkie kraje z normalized/v1/.")
    parser.add_argument("--include-duplicates", action="store_true", help="Licz też rekordy duplicate=true (domyślnie pomijane).")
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
        report = run_analyses(
            client,
            settings.bucket,
            slugs,
            include_duplicates=bool(args.include_duplicates),
        )
    except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zamiast stack trace
        print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
        return 1

    if report.get("failures"):
        report = dict(report)
        report["failures"] = [_redact(f, settings) for f in report["failures"]]

    if args.json_output:
        output_text = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        output_text = format_analyses_text(report)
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
