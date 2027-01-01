"""Silnik kursów DAWID — devig, EV, CLV i konsensus bukmacherów.

Czyste funkcje bez sieci i bez dostępu do danych: wejściem są liczbowe kursy
dziesiętne, wyjściem prawdopodobieństwa po usunięciu marży oraz metryki
zgodne z ``.claude/skills/model-discipline/SKILL.md``.

Zasady:
- surowe odwrotności kursów (``implied``) zawsze sumują się do > 1 (marża);
- EV liczymy wyłącznie na prawdopodobieństwie **po devig**;
- CLV wymaga osobnego kursu zamknięcia — bez niego wynik to ``None``,
  nigdy podmiana kursem z innego momentu.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

METHODS = ("proportional", "additive", "shin")
_EPS = 1e-9


def implied_probs(odds: Sequence[float]) -> tuple[float, ...]:
    """Surowe odwrotności kursów (przed devig)."""
    for value in odds:
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 1.0:
            raise ValueError(f"invalid_odds: {value!r}")
    return tuple(1.0 / float(value) for value in odds)


def margin(odds: Sequence[float]) -> float:
    """Nadwyżka bukmachera (overround), np. 0.045 = 4,5% marży."""
    return sum(implied_probs(odds)) - 1.0


def devig_proportional(odds: Sequence[float]) -> tuple[float, ...]:
    """Normalizacja odwrotności do sumy 1 (metoda bazowa)."""
    raw = implied_probs(odds)
    total = sum(raw)
    return tuple(p / total for p in raw)


def devig_additive(odds: Sequence[float]) -> tuple[float, ...]:
    """Równomierne odjęcie marży od każdego prawdopodobieństwa."""
    raw = implied_probs(odds)
    over = sum(raw) - 1.0
    adjusted = [max(p - over / len(raw), _EPS) for p in raw]
    total = sum(adjusted)
    return tuple(p / total for p in adjusted)


def devig_shin(odds: Sequence[float]) -> tuple[float, ...]:
    """Devig wg Shin (1993) — udział insiderów ``z`` wyznaczany bisekcją.

    ``p_i(z) = (sqrt(z^2 + 4(1-z) * raw_i^2 / sum(raw)) - z) / (2(1-z))``,
    ``z`` takie, że ``sum(p_i) = 1``. Przy z = 0 daje to proporcjonalną
    normalizację z ważeniem kwadratowym, przy z -> 1 granicę ``raw_i^2/sum(raw)``.
    """
    raw = implied_probs(odds)
    booksum = sum(raw)
    n = len(raw)

    def probs(z: float) -> tuple[float, ...]:
        if 1.0 - z < 1e-9:
            return tuple(p * p / booksum for p in raw)
        denom = 2.0 * (1.0 - z)
        return tuple((math.sqrt(z * z + 4.0 * (1.0 - z) * p * p / booksum) - z) / denom for p in raw)

    lo, hi = 0.0, 1.0 - 1e-8
    for _ in range(90):
        mid = (lo + hi) / 2.0
        if sum(probs(mid)) > 1.0:
            lo = mid
        else:
            hi = mid
    return probs((lo + hi) / 2.0)


_DEVIG = {
    "proportional": devig_proportional,
    "additive": devig_additive,
    "shin": devig_shin,
}


def devig(odds: Sequence[float], method: str = "proportional") -> tuple[float, ...]:
    """Prawdopodobieństwa po usunięciu marży wybraną metodą."""
    if method not in _DEVIG:
        raise ValueError(f"unknown_devig_method: {method}")
    return _DEVIG[method](odds)


def fair_odds(probs: Sequence[float]) -> tuple[float, ...]:
    """Kursy uczciwe 1/p."""
    return tuple(1.0 / p if p > 0 else math.inf for p in probs)


def ev(prob: float, offered_odds: float) -> float:
    """Oczekiwana wartość 1u przy stałym kursie: ``p * kurs - 1``."""
    if not math.isfinite(offered_odds) or offered_odds <= 1.0:
        raise ValueError(f"invalid_odds: {offered_odds!r}")
    return prob * offered_odds - 1.0


def clv(entered_odds: float, closing_odds: float, *, method: str = "proportional") -> float | None:
    """Closing Line Value względem devig kursu zamknięcia (1X2/1-wymiar).

    ``CLV = p_devig_zamknięcia * twój_kurs - 1``; ``None`` gdy brak kursu
    zamknięcia. Dla rynku 1X2 użyj ``clv_1x2`` z trzema kursami.
    """
    if closing_odds is None:
        return None
    p_close = devig([closing_odds], method)[0]
    return p_close * entered_odds - 1.0


def clv_1x2(
    entered: Sequence[float], closing: Sequence[float], outcome: int, *, method: str = "proportional"
) -> float | None:
    """CLV dla wybranego wyniku 1X2 (indeks 0=1, 1=X, 2=2)."""
    if closing is None or any(o is None for o in closing):
        return None
    if not (0 <= outcome < len(entered)):
        raise ValueError("invalid_outcome")
    p_close = devig(closing, method)[outcome]
    return p_close * entered[outcome] - 1.0


def odds_1x2(record: Mapping[str, Any], style: str = "prefix") -> tuple[float, float, float] | None:
    """Wyciągnij trzy kursy 1X2 z rekordu.

    ``style="prefix"`` -> ``odds_home/odds_draw/odds_away`` (rekord znormalizowany),
    ``style="suffix"`` -> ``home_odds/draw_odds/away_odds`` (tabela ``public.odds``).
    """
    keys = (
        ("odds_home", "odds_draw", "odds_away")
        if style == "prefix"
        else ("home_odds", "draw_odds", "away_odds")
    )
    raw = [record.get(k) for k in keys]
    if any(v is None for v in raw):
        return None
    try:
        out = tuple(float(v) for v in raw)
    except (TypeError, ValueError):
        return None
    if any(not math.isfinite(v) or v <= 1.0 for v in out):
        return None
    return out  # type: ignore[return-value]


def consensus_odds(
    rows: Sequence[Mapping[str, Any]], *, prefer_closing: bool = False
) -> tuple[float, float, float] | None:
    """Konsensus kursów 1X2 z wierszy tabeli ``odds`` per bukmacher.

    Każdy wiersz powinien mieć ``home_odds``, ``draw_odds``, ``away_odds``
    oraz opcjonalnie ``is_closing``. Dla każdego bukmachera bierzemy ostatni
    zapis (zamknięcie, gdy ``prefer_closing``), potem uśredniamy po księgach.
    """
    by_book: dict[str, tuple[float, float, float]] = {}
    for row in rows:
        book = str(row.get("book") or "unknown")
        if prefer_closing and not row.get("is_closing"):
            continue
        triple = odds_1x2(row, "suffix")
        if triple is None:
            continue
        by_book[book] = triple
    if not by_book:
        return None
    return tuple(
        sum(triple[i] for triple in by_book.values()) / len(by_book) for i in range(3)
    )  # type: ignore[return-value]


def summarize_market(
    rows: Sequence[Mapping[str, Any]], *, method: str = "proportional"
) -> dict[str, Any]:
    """Podsumowanie tabeli ``odds``: marża, devig metodami, konsensus, CLV."""
    opening = consensus_odds(rows)
    closing = consensus_odds(rows, prefer_closing=True)
    result: dict[str, Any] = {
        "books": len({str(r.get("book") or "unknown") for r in rows}),
        "snapshots": len(rows),
        "opening_odds": list(opening) if opening else None,
        "closing_odds": list(closing) if closing else None,
        "margin_opening": margin(opening) if opening else None,
        "margin_closing": margin(closing) if closing else None,
        "devig_opening": {
            m: list(devig(opening, m)) for m in METHODS
        } if opening else {},
        "closing_available": closing is not None,
    }
    result["clv"] = None
    if opening and closing:
        result["clv"] = [clv_1x2(opening, closing, i, method=method) for i in range(3)]
    return result
