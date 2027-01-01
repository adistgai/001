"""Silnik backtestu i rejestru zakładów DAWID (Supabase/SQL).

Raport zawsze zaczyna się od stawki płaskiej 1u (flat) — staking procentowy
(Kelly) jest tylko dodatkiem, nigdy zamiennikiem. Każdy wynik niesie ``n``,
przedziały ufności (bootstrap) i jawną bramę decyzyjną
SHIP / KILL / INCUBATE zgodnie z ``.claude/skills/model-discipline/SKILL.md``.

Dane wejściowe: wiersze ``public.predictions`` (predykcje walk-forward
z zapisanym ``prediction_at``) oraz opcjonalnie ``public.odds`` (kursy
zamknięcia). Moduł nie czyta Tigris ani nie wymaga sieci; zapis do Supabase
przechodzi przez ``src.supabase_load.SupabaseRestClient``.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from src.odds_engine import devig, ev, odds_1x2

MARKETS = ("1x2_home", "1x2_draw", "1x2_away")
MIN_SHIP_N = 200


@dataclass(frozen=True)
class Bet:
    date: str
    country: str
    match_id: str
    market: str
    selection: str
    odds: float
    p_model: float
    p_devig: float
    outcome: int  # 1 = wygrana, 0 = przegrana
    stake: float = 1.0
    odds_closing: float | None = None
    p_devig_closing: float | None = None
    strategy: str = "flat1u"
    prediction_at: str | None = None

    @property
    def profit(self) -> float:
        return self.stake * (self.odds - 1.0) if self.outcome == 1 else -self.stake

    @property
    def edge(self) -> float:
        return self.p_model - self.p_devig

    @property
    def expected_value(self) -> float:
        return ev(self.p_devig, self.odds)

    @property
    def clv(self) -> float | None:
        if self.p_devig_closing is None or self.odds_closing is None:
            return None
        return self.p_devig_closing * self.odds - 1.0

    def to_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["ev"] = round(self.expected_value, 6)
        row["clv"] = round(self.clv, 6) if self.clv is not None else None
        return row


def _outcome_index(result_1x2: Any) -> int | None:
    if result_1x2 in ("1", "H", "home", 0):
        return 0
    if result_1x2 in ("X", "D", "draw", 1):
        return 1
    if result_1x2 in ("2", "A", "away", 2):
        return 2
    return None


def bets_from_predictions(
    rows: Sequence[Mapping[str, Any]],
    *,
    edge_threshold: float = 0.05,
    devig_method: str = "proportional",
    min_odds: float = 1.01,
    require_prediction_before_kickoff: bool = True,
) -> list[Bet]:
    """Zbuduj rejestr zakładów z wierszy ``public.predictions``.

    Wiersz może mieć ``p_home/p_draw/p_away``, ``odds_home/odds_draw/odds_away``,
    ``odds_closing_*``, ``result_1x2`` oraz ``prediction_at`` / ``kickoff``.
    Zakład powstaje tylko gdy ``p_model - p_devig >= edge_threshold``.
    """
    bets: list[Bet] = []
    for row in rows:
        if require_prediction_before_kickoff:
            at, kickoff = row.get("prediction_at"), row.get("kickoff")
            if at and kickoff and str(at) >= str(kickoff):
                continue  # zakaz wycieku: predykcja musi być przed kickoffem
        odds = odds_1x2(row, "prefix")
        if odds is None:
            continue
        p_market = devig(odds, devig_method)
        closing = odds_1x2(row, "closing_odds")
        p_closing = devig(closing, devig_method) if closing else None
        outcome = _outcome_index(row.get("result_1x2"))
        if outcome is None:
            continue  # mecz nierozegrany — nie rozliczamy
        for i, market in enumerate(MARKETS):
            p_model = row.get(("p_home", "p_draw", "p_away")[i])
            if p_model is None:
                continue
            try:
                p_model = float(p_model)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(p_model) or not (0.0 < p_model < 1.0):
                continue
            if odds[i] < min_odds or p_model - p_market[i] < edge_threshold:
                continue
            bets.append(
                Bet(
                    date=str(row.get("date") or ""),
                    country=str(row.get("country") or ""),
                    match_id=str(row.get("match_id") or ""),
                    market=market,
                    selection=("1", "X", "2")[i],
                    odds=odds[i],
                    p_model=p_model,
                    p_devig=p_market[i],
                    outcome=1 if outcome == i else 0,
                    odds_closing=closing[i] if closing else None,
                    p_devig_closing=p_closing[i] if p_closing else None,
                    strategy=f"edge>={edge_threshold:g}",
                    prediction_at=row.get("prediction_at"),
                )
            )
    return bets


def _flat_metrics(bets: Sequence[Bet]) -> dict[str, Any]:
    n = len(bets)
    if not n:
        return {"n": 0, "roi": None, "yield": None, "hits": 0, "hit_rate": None,
                "avg_odds": None, "total_profit": 0.0, "max_drawdown": 0.0,
                "equity_curve": [], "avg_ev": None, "clv": None, "clv_n": 0}
    equity = 0.0
    peak = 0.0
    drawdown = 0.0
    hits = 0
    curve: list[float] = []
    for bet in bets:
        equity += bet.profit
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
        hits += bet.outcome
        curve.append(round(equity, 4))
    clv_values = [b.clv for b in bets if b.clv is not None]
    return {
        "n": n,
        "roi": equity / n,  # przy flat 1u = yield
        "yield": equity / n,
        "hits": hits,
        "hit_rate": hits / n,
        "avg_odds": sum(b.odds for b in bets) / n,
        "total_profit": round(equity, 4),
        "max_drawdown": round(drawdown, 4),
        "equity_curve": curve,
        "avg_ev": sum(b.expected_value for b in bets) / n,
        "clv": (sum(clv_values) / len(clv_values)) if clv_values else None,
        "clv_n": len(clv_values),
    }


def _bootstrap_roi_ci(bets: Sequence[Bet], *, samples: int = 1000, seed: int = 42) -> tuple[float, float] | None:
    n = len(bets)
    if n < 2 or samples <= 0:
        return None
    rng = random.Random(seed)
    profits = [b.profit for b in bets]
    means = []
    for _ in range(samples):
        total = 0.0
        for _ in range(n):
            total += profits[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    lo = means[int(0.025 * samples)]
    hi = means[min(samples - 1, int(0.975 * samples))]
    return lo, hi


def _kelly_metrics(bets: Sequence[Bet], fraction: float) -> dict[str, Any] | None:
    if not bets or fraction <= 0:
        return None
    equity = 0.0
    peak = 0.0
    drawdown = 0.0
    stakes = []
    for bet in bets:
        p = bet.p_model
        b = bet.odds - 1.0
        if b <= 0:
            continue
        full = (p * b - (1.0 - p)) / b
        stake = max(0.0, min(0.25, fraction * full))  # cap 25% kapitału
        stakes.append(stake)
        equity += stake * (bet.odds - 1.0) if bet.outcome == 1 else -stake
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    n = len(stakes)
    if not n:
        return None
    return {
        "fraction": fraction,
        "n": n,
        "avg_stake": round(sum(stakes) / n, 5),
        "total_profit": round(equity, 4),
        "roi_on_stake": round(equity / sum(stakes), 5) if sum(stakes) > 0 else None,
        "max_drawdown_units": round(drawdown, 4),
    }


def decision_gate(
    n: int, ci: tuple[float, float] | None, clv: float | None, *, min_n: int = MIN_SHIP_N
) -> dict[str, Any]:
    """Brama SHIP / KILL / INCUBATE — żadnej decyzji przy n < 200."""
    if n < min_n:
        return {"gate": "INCUBATE", "reason": f"n={n} < {min_n}: wynik punktowy to głównie szum"}
    if ci is None:
        return {"gate": "INCUBATE", "reason": "brak przedziału ufności"}
    lo, hi = ci
    if lo > 0 and (clv is None or clv > 0):
        return {"gate": "SHIP", "reason": "dolna granica ROI > 0 i CLV nieujemny"}
    if hi < 0:
        return {"gate": "KILL", "reason": "górna granica ROI < 0"}
    return {"gate": "INCUBATE", "reason": "przedział ufności obejmuje 0 lub brak potwierdzenia CLV"}


def backtest(
    bets: Sequence[Bet],
    *,
    bootstrap: int = 1000,
    seed: int = 42,
    kelly_fraction: float = 0.0,
    min_ship_n: int = MIN_SHIP_N,
) -> dict[str, Any]:
    """Pełny raport backtestu: flat 1u jako baza, bootstrap CI, roki, brama."""
    flat = _flat_metrics(bets)
    ci = _bootstrap_roi_ci(bets, samples=bootstrap, seed=seed) if bootstrap else None
    by_year: dict[str, list[Bet]] = defaultdict(list)
    by_market: dict[str, list[Bet]] = defaultdict(list)
    for bet in bets:
        by_year[(bet.date or "?")[:4]].append(bet)
        by_market[bet.market].append(bet)
    years = {
        year: {"n": len(items), "roi": round(_flat_metrics(items)["roi"], 5),
               "profit": round(sum(b.profit for b in items), 4)}
        for year, items in sorted(by_year.items())
    }
    markets = {
        key: {"n": len(items), "roi": round(_flat_metrics(items)["roi"], 5)}
        for key, items in sorted(by_market.items())
    }
    report = {
        "flat": flat,
        "roi_ci95": [round(ci[0], 5), round(ci[1], 5)] if ci else None,
        "sample_warning": flat["n"] < min_ship_n,
        "gate": decision_gate(flat["n"], ci, flat["clv"], min_n=min_ship_n),
        "by_year": years,
        "by_market": markets,
        "kelly": _kelly_metrics(bets, kelly_fraction),
        "devig_method": "proportional",
        "staking_primary": "flat1u",
    }
    return report


def write_bets_to_supabase(client: Any, bets: Sequence[Bet], *, batch_size: int = 500) -> int:
    """Upsert rejestru zakładów do ``public.bet_ledger`` (wymaga klucza service_role)."""
    from src.supabase_load import upsert_resilient

    rows = [b.to_row() for b in bets]
    saved = 0
    for start in range(0, len(rows), batch_size):
        chunk = rows[start : start + batch_size]
        ok, _bad = upsert_resilient(client, chunk)
        saved += ok
    return saved
