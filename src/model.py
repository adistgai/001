"""Model pilotowy Poisson/Dixon-Coles (etap 4 planu DAWID) — walk-forward v1.

Czyta wyłącznie ``normalized/v1/<kraj>.json`` i dla jednej ligi liczy predykcje
Poissona (z korektą Dixona-Colesa na niskie wyniki) w protokole walk-forward:

- predykcje są liczone **grupami po dacie meczu**: model dla meczu z daty ``d``
  jest trenowany wyłącznie na meczach o ``match_date < d`` (zero wycieku
  z przyszłości i z meczów rozgrywanych tego samego dnia);
- okno treningowe jest rosnące (expanding), model refitowany co
  ``refit_every`` predykcji (na granicy dat), start po ``min_train`` meczach;
- siła ataku i obrony jest estymowana **osobno dla domu i wyjazdu**
  (cztery zestawy parametrów drużyn + bazy goli domu/wyjazdu, jak zaleca
  ``.claude/skills/model-discipline/SKILL.md``); brak wag czasowych w v1 —
  to jawne ograniczenie pilotażu, nie cichy wyjątek;
- ``rho`` korekty Dixona-Colesa dobierane jest wyłącznie na oknie treningowym
  (siatka), nigdy na okresie testowym.

Metryki (zawsze z liczbą prób ``n``): log-loss i Brier modelu vs baseline
(częstości 1X2 z treningu) vs prawdopodobieństw rynkowych po devig kursów
``be_odds`` (na podzbiorze z kursami), kalibracja decylowa per klasa 1X2 oraz
dla rynków BTTS i over 2,5 wyprowadzonych z macierzy wyników, rozbicie per rok
kalendarzowy, oraz **hipotetyczna** symulacja zakładów flat 1u wg reguły
``edge = p_model - p_devig >= próg``. Moment zapisu kursów w rekordzie źródłowym
nie jest znany, dlatego raport jawnie oznacza ROI jako symulację na kursach
z rekordu, a CLV jako niedostępny (brak osobnych kursów zamknięcia).

Domyślnie pomija kopie ``duplicate=true`` (spójnie z analizami).

Wybór lig: katalog lig z danych (``--list-leagues``) wypisuje gotowe
specyfikacje ``kraj:Liga``; jedną ligę wybiera ``--country`` + ``--league``,
wiele lig naraz — powtarzalne ``--league-spec "kraj:Liga"`` (batch: payload
kraju pobierany raz, błąd jednej ligi nie zatrzymuje pozostałych).

Przykłady::

    python -m src.model --list-leagues --country england
    python -m src.model --country england --league "Premier League"
    python -m src.model --league-spec "england:Premier League" --league-spec "poland:Ekstraklasa"
    python -m src.model --country poland --league Ekstraklasa --min-train 800 --json

Kody wyjścia: 0 = OK, 1 = błąd pobrania / za mało danych, 2 = brak konfiguracji.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
MODEL_VERSION = "v1"

DEFAULT_MIN_TRAIN = 1000
DEFAULT_REFIT_EVERY = 100
DEFAULT_BET_MIN_EDGE = 0.05

MAX_GOALS = 12
_PSEUDO_GOALS = 1.0  # pseudocount (shrinkage) przy aktualizacjach att/def
_MAX_FIT_CYCLES = 80
_FIT_TOL = 1e-6
_PARAM_CLAMP = 3.0
_EXP_CLAMP_HI = 4.0
_EXP_CLAMP_LO = -9.0
_RHO_GRID = tuple(i / 100.0 for i in range(-25, 26))
_OUTCOME_CLASSES = ("1", "X", "2")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _clean_str(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _round(value: Any, digits: int = 4) -> Any:
    if value is None:
        return None
    return round(float(value), digits)


def outcome_1x2(home_goals: int, away_goals: int) -> str:
    if home_goals > away_goals:
        return "1"
    if home_goals < away_goals:
        return "2"
    return "X"


def devig_probs(odds: Sequence[float]) -> tuple[float, float, float]:
    """Proporcjonalny devig trójki kursów (suma odwrotności normalizowana do 1)."""
    inv = [1.0 / float(o) for o in odds]
    total = sum(inv)
    return (inv[0] / total, inv[1] / total, inv[2] / total)


@dataclass(frozen=True)
class MatchRecord:
    date: str
    home: str
    away: str
    home_goals: int
    away_goals: int
    league: str | None = None
    kickoff_time: str | None = None
    match_id: str | None = None
    odds: tuple[float, float, float] | None = None  # be_odds (home, draw, away)

    @property
    def outcome(self) -> str:
        return outcome_1x2(self.home_goals, self.away_goals)

    @property
    def btts(self) -> bool:
        return self.home_goals > 0 and self.away_goals > 0

    @property
    def over25(self) -> bool:
        return self.home_goals + self.away_goals > 2


@dataclass
class FitResult:
    base_home: float  # log bazowych goli gospodarza (neutralne drużyny)
    base_away: float
    attack_home: dict[str, float]
    attack_away: dict[str, float]
    defence_home: dict[str, float]  # słabość obrony w meczach domowych (więcej = gorzej)
    defence_away: dict[str, float]
    rho: float
    teams: tuple[str, ...]
    train_n: int
    train_from: str
    train_to: str
    cycles: int


def _record_odds(record: Mapping[str, Any]) -> tuple[float, float, float] | None:
    group = record.get("be_odds")
    if not isinstance(group, Mapping):
        return None
    home, draw, away = group.get("home"), group.get("draw"), group.get("away")
    if all(_is_number(v) and float(v) > 1.0 for v in (home, draw, away)):
        return (float(home), float(draw), float(away))
    return None


def select_matches(
    records: Sequence[Mapping[str, Any]],
    *,
    league: str | None = None,
    include_duplicates: bool = False,
) -> list[MatchRecord]:
    """Filtruj rekordy kanoniczne do meczów pilotażu (rozegrane, z datą i drużynami)."""
    league_clean = league.strip() if league else None
    selected: list[MatchRecord] = []
    for record in records:
        if not include_duplicates and record.get("duplicate"):
            continue
        ft_home, ft_away = record.get("ft_home"), record.get("ft_away")
        if not (_is_int(ft_home) and _is_int(ft_away)):
            continue
        date = _clean_str(record.get("match_date"))
        if date is None or not _DATE_RE.match(date):
            continue
        home = _clean_str(record.get("home_team"))
        away = _clean_str(record.get("away_team"))
        if home is None or away is None:
            continue
        record_league = _clean_str(record.get("league"))
        if league_clean is not None and record_league != league_clean:
            continue
        selected.append(
            MatchRecord(
                date=date,
                home=home,
                away=away,
                home_goals=int(ft_home),
                away_goals=int(ft_away),
                league=record_league,
                kickoff_time=_clean_str(record.get("kickoff_time")),
                match_id=_clean_str(record.get("match_id")),
                odds=_record_odds(record),
            )
        )
    selected.sort(
        key=lambda m: (m.date, m.kickoff_time or "", m.match_id or "", m.home, m.away)
    )
    return selected


# ---------------------------------------------------------------------------
# Poisson / Dixon-Coles
# ---------------------------------------------------------------------------


def poisson_pmf_list(lam: float, max_goals: int = MAX_GOALS) -> list[float]:
    lam = max(float(lam), 1e-9)
    pmf = [math.exp(-lam)]
    for k in range(1, max_goals + 1):
        pmf.append(pmf[-1] * lam / k)
    return pmf


def dixon_coles_tau(x: int, y: int, lam_home: float, lam_away: float, rho: float) -> float:
    if x == 0 and y == 0:
        return 1.0 - lam_home * lam_away * rho
    if x == 1 and y == 0:
        return 1.0 + lam_away * rho
    if x == 0 and y == 1:
        return 1.0 + lam_home * rho
    if x == 1 and y == 1:
        return 1.0 - rho
    return 1.0


def _clamp_exp_arg(value: float) -> float:
    return min(max(value, _EXP_CLAMP_LO), _EXP_CLAMP_HI)


def _lambdas(
    fit: FitResult, home: str, away: str
) -> tuple[float, float]:
    # defence_home[k] = słabość obrony k u siebie (więcej = więcej traci);
    # defence_away[k] = słabość na wyjeździe. Słabość obrony przeciwnika
    # podnosi λ, więc ją dodajemy: λ gospodarza zależy od defence_away gościa,
    # a λ gościa od defence_home gospodarza.
    lam_home = math.exp(
        _clamp_exp_arg(
            fit.base_home
            + fit.attack_home.get(home, 0.0)
            + fit.defence_away.get(away, 0.0)
        )
    )
    lam_away = math.exp(
        _clamp_exp_arg(
            fit.base_away
            + fit.attack_away.get(away, 0.0)
            + fit.defence_home.get(home, 0.0)
        )
    )
    return lam_home, lam_away


def predict_match(fit: FitResult, home: str, away: str) -> dict[str, float]:
    """Prawdopodobieństwa 1X2/BTTS/over2.5 z macierzy wyników Poissona+D-C."""
    lam_home, lam_away = _lambdas(fit, home, away)
    pmf_home = poisson_pmf_list(lam_home)
    pmf_away = poisson_pmf_list(lam_away)
    p_home = p_draw = p_away = p_btts = p_over25 = total = 0.0
    for x, px in enumerate(pmf_home):
        for y, py in enumerate(pmf_away):
            tau = dixon_coles_tau(x, y, lam_home, lam_away, fit.rho)
            prob = px * py * max(tau, 1e-9)
            total += prob
            if x > y:
                p_home += prob
            elif x == y:
                p_draw += prob
            else:
                p_away += prob
            if x > 0 and y > 0:
                p_btts += prob
            if x + y > 2:
                p_over25 += prob
    if total <= 0:
        return {
            "lam_home": lam_home,
            "lam_away": lam_away,
            "p_home": 1.0 / 3,
            "p_draw": 1.0 / 3,
            "p_away": 1.0 / 3,
            "p_btts": 0.0,
            "p_over25": 0.0,
        }
    return {
        "lam_home": lam_home,
        "lam_away": lam_away,
        "p_home": p_home / total,
        "p_draw": p_draw / total,
        "p_away": p_away / total,
        "p_btts": p_btts / total,
        "p_over25": p_over25 / total,
    }


def _fit_rho(pair_stats: Sequence[tuple[float, float, int, int, int, int, int]]) -> float:
    """Siatka rho maksymalizująca loglik treningu (profil, bez stałych)."""
    prepared = []
    for lam_home, lam_away, n, c00, c01, c10, c11 in pair_stats:
        p00 = math.exp(-(lam_home + lam_away))
        # Pozycje: p00, p01 (=p00*lam_away), p10 (=p00*lam_home), p11.
        prepared.append(
            (lam_home, lam_away, n, c00, c01, c10, c11, p00, p00 * lam_away, p00 * lam_home, p00 * lam_home * lam_away)
        )
    best_rho, best_ll = 0.0, -math.inf
    for rho in _RHO_GRID:
        ll = 0.0
        valid = True
        for lam_home, lam_away, n, c00, c01, c10, c11, p00, p01, p10, p11 in prepared:
            t00 = 1.0 - lam_home * lam_away * rho
            t10 = 1.0 + lam_away * rho
            t01 = 1.0 + lam_home * rho
            t11 = 1.0 - rho
            if min(t00, t01, t10, t11) <= 0:
                valid = False
                break
            norm = 1.0 + p00 * (t00 - 1.0) + p10 * (t10 - 1.0) + p01 * (t01 - 1.0) + p11 * (t11 - 1.0)
            if norm <= 0:
                valid = False
                break
            ll -= n * math.log(norm)
            if c00:
                ll += c00 * math.log(t00)
            if c01:
                ll += c01 * math.log(t01)
            if c10:
                ll += c10 * math.log(t10)
            if c11:
                ll += c11 * math.log(t11)
        if valid and ll > best_ll + 1e-12:
            best_ll, best_rho = ll, rho
    return best_rho


def fit_poisson_dc(
    train: Sequence[MatchRecord], *, max_cycles: int = _MAX_FIT_CYCLES
) -> FitResult:
    """Dopasowanie Poissona (osobno dom/wyjazd) iteracyjnymi aktualizacjami.

    Każdy parametr ma warunek optymalności „zaobserwowane = oczekiwane” dla
    swojej grupy meczów, więc aktualizacje są cyklicznymi krokami MLE
    (z pseudocount shrinkage); po każdym cyklu paramentry są centrowane
    (średnia 0), a bazy pochłaniają przesunięcia. ``rho`` z siatki na końcu.
    """
    if not train:
        raise ValueError("empty_train")
    teams = sorted({m.home for m in train} | {m.away for m in train})
    index = {team: i for i, team in enumerate(teams)}
    n_teams = len(teams)

    # Grupowanie po parach uporządkowanych (gospodarz, gość): statystyki wystarczające.
    groups: dict[tuple[int, int], list[int]] = {}
    for match in train:
        key = (index[match.home], index[match.away])
        bucket = groups.setdefault(key, [0, 0, 0, 0, 0, 0, 0])
        bucket[0] += 1
        bucket[1] += match.home_goals
        bucket[2] += match.away_goals
        if match.home_goals == 0 and match.away_goals == 0:
            bucket[3] += 1
        elif match.home_goals == 0 and match.away_goals == 1:
            bucket[4] += 1
        elif match.home_goals == 1 and match.away_goals == 0:
            bucket[5] += 1
        elif match.home_goals == 1 and match.away_goals == 1:
            bucket[6] += 1
    # (hi, ai, n, c00, c01, c10, c11)
    pairs = [
        (hi, ai, vals[0], vals[3], vals[4], vals[5], vals[6])
        for (hi, ai), vals in groups.items()
    ]

    att_home_obs = [0.0] * n_teams
    att_away_obs = [0.0] * n_teams
    def_home_obs = [0.0] * n_teams
    def_away_obs = [0.0] * n_teams
    total_home_goals = 0.0
    total_away_goals = 0.0
    for match in train:
        hi, ai = index[match.home], index[match.away]
        att_home_obs[hi] += match.home_goals
        att_away_obs[ai] += match.away_goals
        def_home_obs[hi] += match.away_goals
        def_away_obs[ai] += match.home_goals
        total_home_goals += match.home_goals
        total_away_goals += match.away_goals

    n_train = len(train)
    base_home = math.log(max(total_home_goals / n_train, 1e-6))
    base_away = math.log(max(total_away_goals / n_train, 1e-6))
    att_home = [0.0] * n_teams
    att_away = [0.0] * n_teams
    def_home = [0.0] * n_teams
    def_away = [0.0] * n_teams

    def lam_pair(hi: int, ai: int) -> tuple[float, float]:
        return (
            math.exp(_clamp_exp_arg(base_home + att_home[hi] + def_away[ai])),
            math.exp(_clamp_exp_arg(base_away + att_away[ai] + def_home[hi])),
        )

    cycles = 0
    for cycle in range(1, max_cycles + 1):
        cycles = cycle
        max_delta = 0.0
        # 1) Bazy goli domu/wyjścia.
        exp_home_total = 0.0
        exp_away_total = 0.0
        for hi, ai, n, *_ in pairs:
            lam_h, lam_a = lam_pair(hi, ai)
            exp_home_total += n * lam_h
            exp_away_total += n * lam_a
        if exp_home_total > 0 and total_home_goals > 0:
            delta = math.log(total_home_goals / exp_home_total)
            base_home += delta
            max_delta = max(max_delta, abs(delta))
        if exp_away_total > 0 and total_away_goals > 0:
            delta = math.log(total_away_goals / exp_away_total)
            base_away += delta
            max_delta = max(max_delta, abs(delta))
        # 2) Atak (dom osobno, wyjazd osobno).
        exp_att_home = [0.0] * n_teams
        exp_att_away = [0.0] * n_teams
        for hi, ai, n, *_ in pairs:
            lam_h, lam_a = lam_pair(hi, ai)
            exp_att_home[hi] += n * lam_h
            exp_att_away[ai] += n * lam_a
        for k in range(n_teams):
            delta = math.log(
                (att_home_obs[k] + _PSEUDO_GOALS) / (exp_att_home[k] + _PSEUDO_GOALS)
            )
            att_home[k] = min(max(att_home[k] + delta, -_PARAM_CLAMP), _PARAM_CLAMP)
            max_delta = max(max_delta, abs(delta))
            delta = math.log(
                (att_away_obs[k] + _PSEUDO_GOALS) / (exp_att_away[k] + _PSEUDO_GOALS)
            )
            att_away[k] = min(max(att_away[k] + delta, -_PARAM_CLAMP), _PARAM_CLAMP)
            max_delta = max(max_delta, abs(delta))
        # 3) Obrona: słabość = gole tracone względem oczekiwanych.
        exp_def_home = [0.0] * n_teams
        exp_def_away = [0.0] * n_teams
        for hi, ai, n, *_ in pairs:
            lam_h, lam_a = lam_pair(hi, ai)
            exp_def_home[hi] += n * lam_a
            exp_def_away[ai] += n * lam_h
        for k in range(n_teams):
            delta = math.log(
                (def_home_obs[k] + _PSEUDO_GOALS) / (exp_def_home[k] + _PSEUDO_GOALS)
            )
            def_home[k] = min(max(def_home[k] + delta, -_PARAM_CLAMP), _PARAM_CLAMP)
            max_delta = max(max_delta, abs(delta))
            delta = math.log(
                (def_away_obs[k] + _PSEUDO_GOALS) / (exp_def_away[k] + _PSEUDO_GOALS)
            )
            def_away[k] = min(max(def_away[k] + delta, -_PARAM_CLAMP), _PARAM_CLAMP)
            max_delta = max(max_delta, abs(delta))
        # 4) Centrowanie (identyfikowalność); bazy pochłaniają przesunięcia.
        mean_att_home = sum(att_home) / n_teams
        mean_att_away = sum(att_away) / n_teams
        mean_def_home = sum(def_home) / n_teams
        mean_def_away = sum(def_away) / n_teams
        att_home = [v - mean_att_home for v in att_home]
        att_away = [v - mean_att_away for v in att_away]
        def_home = [v - mean_def_home for v in def_home]
        def_away = [v - mean_def_away for v in def_away]
        # λh = bh + att_home + defence_away; λa = ba + attack_away + defence_home.
        # Po centrowaniu (odejmujemy średnie) bazy pochłaniają sumy tych średnich,
        # żeby lambdy się nie zmieniły.
        base_home += mean_att_home + mean_def_away
        base_away += mean_att_away + mean_def_home
        if max_delta < _FIT_TOL:
            break

    def lam_final(hi: int, ai: int) -> tuple[float, float]:
        return (
            math.exp(_clamp_exp_arg(base_home + att_home[hi] + def_away[ai])),
            math.exp(_clamp_exp_arg(base_away + att_away[ai] + def_home[hi])),
        )

    pair_stats = []
    for hi, ai, n, c00, c01, c10, c11 in pairs:
        lam_h, lam_a = lam_final(hi, ai)
        pair_stats.append((lam_h, lam_a, n, c00, c01, c10, c11))
    rho = _fit_rho(pair_stats)

    return FitResult(
        base_home=base_home,
        base_away=base_away,
        attack_home={team: att_home[index[team]] for team in teams},
        attack_away={team: att_away[index[team]] for team in teams},
        defence_home={team: def_home[index[team]] for team in teams},
        defence_away={team: def_away[index[team]] for team in teams},
        rho=rho,
        teams=tuple(teams),
        train_n=n_train,
        train_from=train[0].date,
        train_to=train[-1].date,
        cycles=cycles,
    )


# ---------------------------------------------------------------------------
# Walk-forward i metryki
# ---------------------------------------------------------------------------


def walk_forward_predictions(
    matches: Sequence[MatchRecord],
    *,
    min_train: int = DEFAULT_MIN_TRAIN,
    refit_every: int = DEFAULT_REFIT_EVERY,
) -> tuple[list[dict[str, Any]], FitResult | None, int]:
    """Predykcje mecz po meczu, grupowane datami (bez wycieku w obrębie daty).

    Zwraca (predykcje, ostatni fit albo None, liczba fitów).
    """
    by_date: dict[str, list[MatchRecord]] = defaultdict(list)
    for match in matches:
        by_date[match.date].append(match)

    train: list[MatchRecord] = []
    outcome_counts: Counter[str] = Counter()
    btts_count = 0
    over25_count = 0
    fit: FitResult | None = None
    fits = 0
    since_fit = 10**9
    predictions: list[dict[str, Any]] = []

    for date in sorted(by_date):
        day_matches = by_date[date]
        if len(train) >= min_train and (fit is None or since_fit >= refit_every):
            fit = fit_poisson_dc(train)
            fits += 1
            since_fit = 0
        if fit is not None:
            n_base = len(train)
            base_probs = tuple(
                (outcome_counts[cls] + 1) / (n_base + 3) for cls in _OUTCOME_CLASSES
            )
            base_btts = (btts_count + 1) / (n_base + 2)
            base_over25 = (over25_count + 1) / (n_base + 2)
            for match in day_matches:
                pred = predict_match(fit, match.home, match.away)
                probs = (pred["p_home"], pred["p_draw"], pred["p_away"])
                predictions.append(
                    {
                        "date": match.date,
                        "home": match.home,
                        "away": match.away,
                        "home_goals": match.home_goals,
                        "away_goals": match.away_goals,
                        "outcome": match.outcome,
                        "probs": probs,
                        "baseline_probs": base_probs,
                        "p_btts": pred["p_btts"],
                        "base_p_btts": base_btts,
                        "p_over25": pred["p_over25"],
                        "base_p_over25": base_over25,
                        "lam_home": pred["lam_home"],
                        "lam_away": pred["lam_away"],
                        "odds": match.odds,
                        "book_probs": devig_probs(match.odds) if match.odds else None,
                        "unseen_team": match.home not in fit.teams or match.away not in fit.teams,
                    }
                )
                since_fit += 1
        train.extend(day_matches)
        for match in day_matches:
            outcome_counts[match.outcome] += 1
            if match.btts:
                btts_count += 1
            if match.over25:
                over25_count += 1
    return predictions, fit, fits


def _argmax_outcome(probs: Sequence[float]) -> str:
    best = max(range(3), key=lambda i: probs[i])
    return _OUTCOME_CLASSES[best]


def log_loss(prob_triples: Sequence[Sequence[float]], outcomes: Sequence[str]) -> float:
    if not outcomes:
        return 0.0
    total = 0.0
    for probs, outcome in zip(prob_triples, outcomes):
        p = probs[_OUTCOME_CLASSES.index(outcome)]
        total += -math.log(max(p, 1e-12))
    return total / len(outcomes)


def brier_score(prob_triples: Sequence[Sequence[float]], outcomes: Sequence[str]) -> float:
    if not outcomes:
        return 0.0
    total = 0.0
    for probs, outcome in zip(prob_triples, outcomes):
        for i, cls in enumerate(_OUTCOME_CLASSES):
            total += (probs[i] - (1.0 if outcome == cls else 0.0)) ** 2
    return total / len(outcomes)


def binary_log_loss(probs: Sequence[float], flags: Sequence[bool]) -> float:
    if not flags:
        return 0.0
    total = 0.0
    for p_value, flag in zip(probs, flags):
        p = min(max(float(p_value), 1e-12), 1.0 - 1e-12)
        total += -(math.log(p) if flag else math.log(1.0 - p))
    return total / len(flags)


def _triple_metrics(
    predictions: Sequence[Mapping[str, Any]], probs_key: str
) -> dict[str, Any]:
    triples = [p[probs_key] for p in predictions]
    outcomes = [str(p["outcome"]) for p in predictions]
    correct = sum(1 for p in predictions if _argmax_outcome(p[probs_key]) == p["outcome"])
    n = len(predictions)
    return {
        "n": n,
        "log_loss": _round(log_loss(triples, outcomes)),
        "brier": _round(brier_score(triples, outcomes)),
        "accuracy_pct": _round(100.0 * correct / n, 1) if n else 0.0,
    }


def simulate_betting(
    predictions: Sequence[Mapping[str, Any]], *, min_edge: float = DEFAULT_BET_MIN_EDGE
) -> dict[str, Any]:
    """Hipotetyczny flat 1u: zakład na wynik z max edge vs devig, gdy edge >= próg."""
    bets = []
    for pred in predictions:
        odds = pred.get("odds")
        book = pred.get("book_probs")
        if not odds or not book:
            continue
        probs = pred["probs"]
        edges = [probs[i] - book[i] for i in range(3)]
        best = max(range(3), key=lambda i: edges[i])
        if edges[best] < min_edge:
            continue
        won = _OUTCOME_CLASSES[best] == pred["outcome"]
        bets.append(
            {
                "outcome": _OUTCOME_CLASSES[best],
                "odds": float(odds[best]),
                "edge": edges[best],
                "profit": (float(odds[best]) - 1.0) if won else -1.0,
                "won": won,
            }
        )
    n = len(bets)
    profit = sum(b["profit"] for b in bets)
    return {
        "n_bets": n,
        "wins": sum(1 for b in bets if b["won"]),
        "hit_pct": _round(100.0 * sum(1 for b in bets if b["won"]) / n, 1) if n else 0.0,
        "mean_odds": _round(sum(b["odds"] for b in bets) / n, 3) if n else 0.0,
        "staked_units": float(n),
        "profit_units": _round(profit, 3),
        "roi_pct": _round(100.0 * profit / n, 2) if n else 0.0,
        "min_edge": min_edge,
        "by_outcome": {
            cls: sum(1 for b in bets if b["outcome"] == cls) for cls in _OUTCOME_CLASSES
        },
    }


def _decile_bins(
    items: Sequence[tuple[float, bool]], *, n_bins: int = 10
) -> list[dict[str, Any]]:
    """Decyle wg prawdopodobieństwa: równe liczebności, mean_pred vs obs_freq."""
    if not items:
        return []
    ordered = sorted(items, key=lambda item: item[0])
    n = len(ordered)
    base, remainder = divmod(n, n_bins)
    rows = []
    start = 0
    for bin_no in range(n_bins):
        size = base + (1 if bin_no < remainder else 0)
        if size == 0:
            continue
        chunk = ordered[start : start + size]
        start += size
        rows.append(
            {
                "bin": bin_no + 1,
                "n": len(chunk),
                "mean_pred": _round(sum(p for p, _ in chunk) / len(chunk)),
                "obs_freq": _round(sum(1 for _, flag in chunk if flag) / len(chunk)),
            }
        )
    return rows


def calibration_tables(predictions: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    for i, cls in enumerate(_OUTCOME_CLASSES):
        items = [(float(p["probs"][i]), p["outcome"] == cls) for p in predictions]
        tables[f"1x2_{cls}"] = _decile_bins(items)
    tables["btts"] = _decile_bins(
        [
            (
                float(p["p_btts"]),
                p["home_goals"] > 0 and p["away_goals"] > 0,
            )
            for p in predictions
        ]
    )
    tables["over25"] = _decile_bins(
        [
            (
                float(p["p_over25"]),
                p["home_goals"] + p["away_goals"] > 2,
            )
            for p in predictions
        ]
    )
    return tables


def _period_breakdown(
    predictions: Sequence[Mapping[str, Any]], *, min_edge: float
) -> list[dict[str, Any]]:
    by_year: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for pred in predictions:
        by_year[str(pred["date"])[:4]].append(pred)
    rows = []
    for year in sorted(by_year):
        subset = by_year[year]
        with_odds = [p for p in subset if p.get("book_probs")]
        betting = simulate_betting(subset, min_edge=min_edge)
        rows.append(
            {
                "period": year,
                "n": len(subset),
                "model_log_loss": _triple_metrics(subset, "probs")["log_loss"],
                "baseline_log_loss": _triple_metrics(subset, "baseline_probs")["log_loss"],
                "book_log_loss": (
                    _triple_metrics(with_odds, "book_probs")["log_loss"] if with_odds else None
                ),
                "n_with_odds": len(with_odds),
                "n_bets": betting["n_bets"],
                "betting_roi_pct": betting["roi_pct"] if betting["n_bets"] else None,
            }
        )
    return rows


def build_report(
    matches: Sequence[MatchRecord],
    *,
    min_train: int = DEFAULT_MIN_TRAIN,
    refit_every: int = DEFAULT_REFIT_EVERY,
    bet_min_edge: float = DEFAULT_BET_MIN_EDGE,
) -> dict[str, Any]:
    predictions, fit, fits = walk_forward_predictions(
        matches, min_train=min_train, refit_every=refit_every
    )
    eligible_from = matches[0].date if matches else None
    eligible_to = matches[-1].date if matches else None
    failures: list[str] = []
    if not predictions:
        failures.append(
            "insufficient_data_for_walk_forward "
            f"(eligible={len(matches)}, min_train={min_train})"
        )

    with_odds = [p for p in predictions if p.get("book_probs")]
    metrics = {
        "model": _triple_metrics(predictions, "probs"),
        "baseline_freq": _triple_metrics(predictions, "baseline_probs"),
        "book_devig": _triple_metrics(with_odds, "book_probs") if with_odds else {"n": 0},
        "model_on_odds_subset": _triple_metrics(with_odds, "probs") if with_odds else {"n": 0},
        "btts": {
            "model_log_loss": _round(
                binary_log_loss(
                    [p["p_btts"] for p in predictions],
                    [p["home_goals"] > 0 and p["away_goals"] > 0 for p in predictions],
                )
            ),
            "baseline_log_loss": _round(
                binary_log_loss(
                    [p["base_p_btts"] for p in predictions],
                    [p["home_goals"] > 0 and p["away_goals"] > 0 for p in predictions],
                )
            ),
        },
        "over25": {
            "model_log_loss": _round(
                binary_log_loss(
                    [p["p_over25"] for p in predictions],
                    [p["home_goals"] + p["away_goals"] > 2 for p in predictions],
                )
            ),
            "baseline_log_loss": _round(
                binary_log_loss(
                    [p["base_p_over25"] for p in predictions],
                    [p["home_goals"] + p["away_goals"] > 2 for p in predictions],
                )
            ),
        },
    }
    betting = simulate_betting(predictions, min_edge=bet_min_edge)
    expected_goals = {
        "pred_home": _round(
            sum(p["lam_home"] for p in predictions) / len(predictions), 3
        )
        if predictions
        else 0.0,
        "actual_home": _round(
            sum(p["home_goals"] for p in predictions) / len(predictions), 3
        )
        if predictions
        else 0.0,
        "pred_away": _round(
            sum(p["lam_away"] for p in predictions) / len(predictions), 3
        )
        if predictions
        else 0.0,
        "actual_away": _round(
            sum(p["away_goals"] for p in predictions) / len(predictions), 3
        )
        if predictions
        else 0.0,
    }
    latest_fit = None
    if fit is not None:
        def _top(values: dict[str, float], *, reverse: bool = True) -> list[dict[str, Any]]:
            ordered = sorted(values.items(), key=lambda kv: kv[1], reverse=reverse)
            return [
                {"team": team, "value": _round(value, 3)} for team, value in ordered[:3]
            ]

        latest_fit = {
            "fits": fits,
            "rho": _round(fit.rho, 3),
            "base_home_goals": _round(math.exp(fit.base_home), 3),
            "base_away_goals": _round(math.exp(fit.base_away), 3),
            "home_adv_log": _round(fit.base_home - fit.base_away, 3),
            "train_n": fit.train_n,
            "train_from": fit.train_from,
            "train_to": fit.train_to,
            "teams": len(fit.teams),
            "top_attack_home": _top(fit.attack_home),
            "top_attack_away": _top(fit.attack_away),
            "weakest_defence_home": _top(fit.defence_home),
            "weakest_defence_away": _top(fit.defence_away),
        }

    return {
        "ok": not failures,
        "failures": failures,
        "model_version": MODEL_VERSION,
        "method": {
            "model": "independent Poisson (per home/away attack & defence) + Dixon-Coles tau",
            "protocol": "walk-forward by match_date (expanding window, no same-date leakage)",
            "min_train": min_train,
            "refit_every": refit_every,
            "bet_min_edge": bet_min_edge,
            "max_goals_grid": MAX_GOALS,
            "time_decay": None,
        },
        "data": {
            "eligible_matches": len(matches),
            "eligible_from": eligible_from,
            "eligible_to": eligible_to,
            "test_n": len(predictions),
            "test_from": predictions[0]["date"] if predictions else None,
            "test_to": predictions[-1]["date"] if predictions else None,
            "n_with_odds": len(with_odds),
            "unseen_team_predictions": sum(1 for p in predictions if p["unseen_team"]),
        },
        "metrics": metrics,
        "expected_goals": expected_goals,
        "calibration_deciles": calibration_tables(predictions),
        "betting_hypothetical": {
            **betting,
            "stake": "flat 1 unit",
            "caveat": (
                "Symulacja hipotetyczna na kursach be_odds zapisanych w rekordzie; "
                "moment kursu nie jest znany w źródle, więc ROI nie jest dowodem "
                "przewagi dostępnej przed meczem."
            ),
        },
        "clv": {
            "available": False,
            "reason": "brak osobnych kursów zamknięcia (jeden zestaw kursów w rekordzie)",
        },
        "period_breakdown": _period_breakdown(predictions, min_edge=bet_min_edge),
        "latest_fit": latest_fit,
    }


def analyze_payload(
    payload: Any,
    *,
    country_slug: str,
    league: str,
    include_duplicates: bool = False,
    min_train: int = DEFAULT_MIN_TRAIN,
    refit_every: int = DEFAULT_REFIT_EVERY,
    bet_min_edge: float = DEFAULT_BET_MIN_EDGE,
) -> dict[str, Any]:
    """Raport pilotażu dla jednej ligi z envelopu normalized/v1."""
    if not isinstance(payload, Mapping):
        raise TypeError("payload_not_an_object")
    raw_matches = payload.get("matches")
    if not isinstance(raw_matches, list):
        raise TypeError("matches_not_a_list")
    records = [r for r in raw_matches if isinstance(r, Mapping)]
    matches = select_matches(
        records, league=league, include_duplicates=include_duplicates
    )
    report = build_report(
        matches,
        min_train=min_train,
        refit_every=refit_every,
        bet_min_edge=bet_min_edge,
    )
    return {
        "country_slug": country_slug,
        "league": league,
        "source_key": payload.get("source_key"),
        "records_in_file": len(raw_matches),
        "include_duplicates": include_duplicates,
        **report,
    }


def run_model(
    client: Any,
    bucket: str,
    country_slug: str,
    *,
    league: str,
    include_duplicates: bool = False,
    min_train: int = DEFAULT_MIN_TRAIN,
    refit_every: int = DEFAULT_REFIT_EVERY,
    bet_min_edge: float = DEFAULT_BET_MIN_EDGE,
) -> dict[str, Any]:
    key = f"{NORMALIZED_PREFIX}{country_slug}.json"
    payload = get_json(client, bucket, key)
    report = analyze_payload(
        payload,
        country_slug=country_slug,
        league=league,
        include_duplicates=include_duplicates,
        min_train=min_train,
        refit_every=refit_every,
        bet_min_edge=bet_min_edge,
    )
    return {"bucket": bucket, **report}


def parse_league_spec(spec: str) -> tuple[str, str]:
    """Specyfikacja ligi ``"kraj:Liga"`` -> (slug kraju, dokładna nazwa ligi)."""
    text = str(spec or "").strip()
    if ":" not in text:
        raise ValueError(f"invalid_league_spec={spec!r} (expected country:League)")
    slug, league = text.split(":", 1)
    slug = slug.strip().lower()
    league = league.strip()
    if not slug or not league or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
        raise ValueError(f"invalid_league_spec={spec!r} (expected country:League)")
    return slug, league


def derive_normalized_slugs(client: Any, bucket: str) -> list[str]:
    infos = list_object_infos(client, bucket, NORMALIZED_PREFIX)
    slugs: list[str] = []
    for info in infos:
        key = str(info.get("key", ""))
        match = re.match(r"^normalized/v1/([a-z0-9][a-z0-9-]*)\.json$", key)
        if match:
            slugs.append(match.group(1))
    return sorted(slugs)


def list_leagues(
    client: Any,
    bucket: str,
    *,
    country_slug: str | None = None,
    include_duplicates: bool = False,
) -> dict[str, Any]:
    """Katalog lig dostępnych w normalized/v1 jako gotowe specyfikacje do wyboru."""
    slugs = [country_slug] if country_slug else derive_normalized_slugs(client, bucket)
    countries: list[dict[str, Any]] = []
    failures: list[str] = []
    for slug in slugs:
        try:
            payload = get_json(client, bucket, f"{NORMALIZED_PREFIX}{slug}.json")
            if not isinstance(payload, Mapping):
                raise TypeError("payload_not_an_object")
            raw_matches = payload.get("matches")
            if not isinstance(raw_matches, list):
                raise TypeError("matches_not_a_list")
            records = [r for r in raw_matches if isinstance(r, Mapping)]
            by_league: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
            for record in records:
                by_league[_clean_str(record.get("league")) or "?"].append(record)
            rows = []
            for league_name, league_records in by_league.items():
                selected = select_matches(
                    league_records, include_duplicates=include_duplicates
                )
                level = level_for_league(
                    slug, None if league_name == "?" else league_name
                )
                rows.append(
                    {
                        "league": league_name,
                        "spec": f"{slug}:{league_name}",
                        "eligible_matches": len(selected),
                        "with_odds": sum(1 for m in selected if m.odds is not None),
                        "from": selected[0].date if selected else None,
                        "to": selected[-1].date if selected else None,
                        "level": level_label(level),
                    }
                )
            rows.sort(key=lambda row: (-row["eligible_matches"], row["league"]))
            countries.append(
                {
                    "country_slug": slug,
                    "source_key": payload.get("source_key"),
                    "records_in_file": len(raw_matches),
                    "leagues": rows,
                }
            )
        except Exception as exc:  # noqa: BLE001 — błąd jednego kraju nie zatrzymuje reszty
            failures.append(f"{slug}: {type(exc).__name__}: {exc}")
    return {
        "ok": not failures,
        "bucket": bucket,
        "include_duplicates": include_duplicates,
        "countries": countries,
        "failures": failures,
    }


def format_league_list_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Katalog lig modelu DAWID (normalized/v1) — specyfikacje kraj:Liga:",
        f"  bucket: {report.get('bucket')}",
    ]
    for country in report.get("countries", []):
        lines.append(
            f"  [{country.get('country_slug')}] records_in_file={country.get('records_in_file')}"
        )
        for row in country.get("leagues", []):
            lines.append(
                f"    {row['spec']} eligible={row['eligible_matches']}, "
                f"with_odds={row['with_odds']}, [{row['from']}..{row['to']}], level={row['level']}"
            )
    for failure in report.get("failures", []):
        lines.append(f"[FAIL] {failure}")
    lines.append(f"OK: {report.get('ok')}")
    return "\n".join(lines)


def run_model_batch(
    client: Any,
    bucket: str,
    specs: Sequence[tuple[str, str] | str],
    *,
    include_duplicates: bool = False,
    min_train: int = DEFAULT_MIN_TRAIN,
    refit_every: int = DEFAULT_REFIT_EVERY,
    bet_min_edge: float = DEFAULT_BET_MIN_EDGE,
) -> dict[str, Any]:
    """Batch: model dla listy specyfikacji ``kraj:Liga`` (payload kraju raz).

    Błąd pobrania albo za mało danych dla jednej ligi jest odnotowywany
    w ``failures`` i nie zatrzymuje pozostałych lig; ``ok`` jest False,
    gdy którakolwiek liga się nie powiodła.
    """
    parsed = [
        parse_league_spec(spec) if isinstance(spec, str) else (str(spec[0]), str(spec[1]))
        for spec in specs
    ]
    cache: dict[str, Any] = {}
    reports: list[dict[str, Any]] = []
    failures: list[str] = []
    for slug, league in parsed:
        label = f"{slug}:{league}"
        try:
            if slug not in cache:
                cache[slug] = get_json(client, bucket, f"{NORMALIZED_PREFIX}{slug}.json")
            report = analyze_payload(
                cache[slug],
                country_slug=slug,
                league=league,
                include_duplicates=include_duplicates,
                min_train=min_train,
                refit_every=refit_every,
                bet_min_edge=bet_min_edge,
            )
        except Exception as exc:  # noqa: BLE001 — jedna liga nie zatrzymuje batcha
            failures.append(f"{label}: {type(exc).__name__}: {exc}")
            continue
        full_report = {"bucket": bucket, **report}
        reports.append(full_report)
        for failure in full_report.get("failures", []):
            failures.append(f"{label}: {failure}")
    ok = len(reports) == len(parsed) and all(r.get("ok") for r in reports)
    return {
        "ok": ok,
        "bucket": bucket,
        "model_version": MODEL_VERSION,
        "specs": [
            {"country_slug": slug, "league": league, "spec": f"{slug}:{league}"}
            for slug, league in parsed
        ],
        "reports": reports,
        "failures": failures,
    }


def format_model_batch_text(report: Mapping[str, Any]) -> str:
    spec_labels = [item.get("spec") for item in report.get("specs", [])]
    lines = [
        "Model pilotaz DAWID — batch lig (normalized/v1) Poisson/Dixon-Coles v1:",
        f"  bucket: {report.get('bucket')}",
        f"  specs: {', '.join(str(s) for s in spec_labels)}",
        "  summary:",
    ]
    for item in report.get("reports", []):
        label = f"{item.get('country_slug')}:{item.get('league')}"
        metrics = item.get("metrics", {})
        betting = item.get("betting_hypothetical", {})
        book = metrics.get("book_devig", {})
        lines.append(
            f"    [{label}] test_n={item.get('data', {}).get('test_n')}, "
            f"model_ll={metrics.get('model', {}).get('log_loss')}, "
            f"baseline_ll={metrics.get('baseline_freq', {}).get('log_loss')}, "
            f"book_ll={book.get('log_loss') if book.get('n') else None}, "
            f"bets={betting.get('n_bets')}, roi={betting.get('roi_pct')}%"
        )
    for item in report.get("reports", []):
        lines.append("")
        lines.extend(format_model_text(item).splitlines())
    for failure in report.get("failures", []):
        lines.append(f"[FAIL] {failure}")
    lines.append(f"OK: {report.get('ok')}")
    return "\n".join(lines)


def format_model_text(report: Mapping[str, Any]) -> str:
    lines = [
        "Model pilotaz DAWID (normalized/v1) - Poisson/Dixon-Coles v1:",
        f"  bucket: {report.get('bucket')}",
        f"  country/league: {report.get('country_slug')} / {report.get('league')}",
        f"  source_key: {report.get('source_key')}",
    ]
    method = report.get("method", {})
    lines.append(
        "  method: walk-forward po dacie (expanding, bez wycieku tego samego dnia), "
        f"min_train={method.get('min_train')}, refit_every={method.get('refit_every')}, "
        f"bet_min_edge={method.get('bet_min_edge')}, time_decay={method.get('time_decay')}"
    )
    data = report.get("data", {})
    lines.append(
        f"  data: eligible={data.get('eligible_matches')} "
        f"[{data.get('eligible_from')}..{data.get('eligible_to')}], "
        f"test_n={data.get('test_n')} [{data.get('test_from')}..{data.get('test_to')}], "
        f"with_odds={data.get('n_with_odds')}, "
        f"unseen_team_predictions={data.get('unseen_team_predictions')}"
    )
    metrics = report.get("metrics", {})

    def _triple_line(label: str, key: str) -> None:
        item = metrics.get(key, {})
        if item.get("n"):
            lines.append(
                f"  {label}: n={item['n']}, log_loss={item.get('log_loss')}, "
                f"brier={item.get('brier')}, accuracy={item.get('accuracy_pct')}%"
            )
        else:
            lines.append(f"  {label}: n=0")

    _triple_line("model_1x2", "model")
    _triple_line("baseline_freq_1x2", "baseline_freq")
    _triple_line("book_devig_1x2", "book_devig")
    _triple_line("model_on_odds_subset", "model_on_odds_subset")
    goals = report.get("expected_goals", {})
    lines.append(
        f"  expected_goals: pred_home={goals.get('pred_home')} actual_home={goals.get('actual_home')}, "
        f"pred_away={goals.get('pred_away')} actual_away={goals.get('actual_away')}"
    )
    for market in ("btts", "over25"):
        item = metrics.get(market, {})
        lines.append(
            f"  {market}: model_log_loss={item.get('model_log_loss')}, "
            f"baseline_log_loss={item.get('baseline_log_loss')} (n={data.get('test_n')})"
        )
    lines.append("  calibration_deciles (mean_pred vs obs_freq):")
    for table_name, rows in (report.get("calibration_deciles") or {}).items():
        for row in rows:
            lines.append(
                f"    {table_name} bin{row['bin']}: n={row['n']}, "
                f"pred={row['mean_pred']}, actual={row['obs_freq']}"
            )
    betting = report.get("betting_hypothetical", {})
    lines.append(
        f"  betting_hypothetical_flat1u: bets={betting.get('n_bets')}, "
        f"wins={betting.get('wins')}, hit={betting.get('hit_pct')}%, "
        f"mean_odds={betting.get('mean_odds')}, profit_units={betting.get('profit_units')}, "
        f"ROI={betting.get('roi_pct')}% (edge>={betting.get('min_edge')} vs devig)"
    )
    lines.append(f"  betting_caveat: {betting.get('caveat')}")
    clv = report.get("clv", {})
    lines.append(f"  CLV: available={clv.get('available')} ({clv.get('reason')})")
    lines.append("  period_breakdown (per rok kalendarzowy):")
    for row in report.get("period_breakdown", []):
        lines.append(
            f"    {row['period']}: n={row['n']}, model_ll={row['model_log_loss']}, "
            f"baseline_ll={row['baseline_log_loss']}, book_ll={row['book_log_loss']} "
            f"(n_odds={row['n_with_odds']}), bets={row['n_bets']}, roi={row['betting_roi_pct']}%"
        )
    fit = report.get("latest_fit")
    if fit:
        lines.append(
            f"  latest_fit: fits={fit['fits']}, rho={fit['rho']}, "
            f"base_home={fit['base_home_goals']}, base_away={fit['base_away_goals']}, "
            f"home_adv_log={fit['home_adv_log']}, train_n={fit['train_n']} "
            f"[{fit['train_from']}..{fit['train_to']}], teams={fit['teams']}"
        )
        lines.append(f"    top_attack_home: {[(t['team'], t['value']) for t in fit['top_attack_home']]}")
        lines.append(f"    top_attack_away: {[(t['team'], t['value']) for t in fit['top_attack_away']]}")
        lines.append(
            f"    weakest_defence_home: {[(t['team'], t['value']) for t in fit['weakest_defence_home']]}"
        )
        lines.append(
            f"    weakest_defence_away: {[(t['team'], t['value']) for t in fit['weakest_defence_away']]}"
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
        prog="src.model",
        description="Model pilotowy Poisson/Dixon-Coles (walk-forward; jedna liga, lista lig albo katalog lig; tylko odczyt).",
    )
    parser.add_argument("--country", metavar="SLUG", help="Slug kraju, np. england (z --league: jedna liga; z --list-leagues: katalog tego kraju).")
    parser.add_argument("--league", metavar="NAZWA", help='Dokładna nazwa ligi, np. "Premier League" (razem z --country).')
    parser.add_argument("--league-spec", action="append", dest="league_specs", metavar="KRAJ:Liga", help='Liga ze specyfikacji, np. "england:Premier League"; można powtarzać (batch).')
    parser.add_argument("--list-leagues", action="store_true", help="Wypisz katalog lig (gotowe specyfikacje kraj:Liga) zamiast modelu.")
    parser.add_argument("--min-train", type=int, default=DEFAULT_MIN_TRAIN, help="Min. meczów treningowych przed pierwszą predykcją.")
    parser.add_argument("--refit-every", type=int, default=DEFAULT_REFIT_EVERY, help="Refit co tyle predykcji (na granicy dat).")
    parser.add_argument("--bet-min-edge", type=float, default=DEFAULT_BET_MIN_EDGE, help="Próg edge vs devig dla symulacji zakładów.")
    parser.add_argument("--include-duplicates", action="store_true", help="Licz też rekordy duplicate=true (domyślnie pomijane).")
    parser.add_argument("--no-dotenv", action="store_true", help="Nie wczytuj pliku .env.")
    parser.add_argument("--json", action="store_true", dest="json_output", help="Wypisz raport jako JSON.")
    parser.add_argument("--report-out", metavar="FILE", help="Zapisz ten sam raport dodatkowo do pliku (np. do publikacji w repo).")
    args = parser.parse_args(argv)

    if args.list_leagues and (args.league_specs or args.league):
        parser.error("--list-leagues nie łączy się z --league ani --league-spec")
    if args.country and args.league_specs:
        parser.error("wybierz tryb: --country/--league albo --league-spec, nie oba")
    if not args.list_leagues and bool(args.country) != bool(args.league):
        parser.error("--country i --league podawaj razem (albo użyj --league-spec)")
    if not args.list_leagues and not args.league_specs and not args.country:
        parser.error("podaj --country + --league, --league-spec albo --list-leagues")
    specs: list[tuple[str, str]] = []
    if args.league_specs:
        try:
            specs = [parse_league_spec(item) for item in args.league_specs]
        except ValueError as exc:
            parser.error(str(exc))
    elif args.country and args.league:
        specs = [parse_league_spec(f"{args.country}:{args.league}")]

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
        if args.list_leagues:
            report = list_leagues(
                client,
                settings.bucket,
                country_slug=args.country.strip().lower() if args.country else None,
                include_duplicates=bool(args.include_duplicates),
            )
            text_formatter = format_league_list_text
        elif len(specs) == 1:
            slug, league_name = specs[0]
            report = run_model(
                client,
                settings.bucket,
                slug,
                league=league_name,
                include_duplicates=bool(args.include_duplicates),
                min_train=args.min_train,
                refit_every=args.refit_every,
                bet_min_edge=args.bet_min_edge,
            )
            text_formatter = format_model_text
        else:
            report = run_model_batch(
                client,
                settings.bucket,
                specs,
                include_duplicates=bool(args.include_duplicates),
                min_train=args.min_train,
                refit_every=args.refit_every,
                bet_min_edge=args.bet_min_edge,
            )
            text_formatter = format_model_batch_text
    except Exception as exc:  # noqa: BLE001 — CLI raportuje błąd zamiast stack trace
        print(f"FAIL — {_redact(f'{type(exc).__name__}: {exc}', settings)}", file=sys.stderr)
        return 1

    if report.get("failures"):
        report = {**report, "failures": [_redact(f, settings) for f in report["failures"]]}
    for sub_report in report.get("reports", []) or []:
        if sub_report.get("failures"):
            sub_report["failures"] = [
                _redact(f, settings) for f in sub_report["failures"]
            ]

    if args.json_output:
        output_text = json.dumps(report, ensure_ascii=False, indent=2)
    else:
        output_text = text_formatter(report)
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
