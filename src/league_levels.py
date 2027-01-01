"""Uniwersalny builder poziomów ligowych (etap 3B planu DAWID).

System sam wybiera poziom ligi z jej nazwy — bez pytania użytkownika
o akceptację per kraj. Kolejność decyzji:

1. Jawna mapa znanych lig PL/EN/USA/CY (zweryfikowane nazwy z sondy v2),
   w tym ligi równoległe (grupy III ligi, National League North/South itd.)
   jako ten sam poziom.
2. Reguły uniwersalne z tokenów nazwy: ``Division N``, ``Nth Division``,
   ``Liga I/II/III/IV`` / ``I Liga`` … oraz garść dokładnych nazw lig
   najwyższego poziomu (``Premier League``, ``Ekstraklasa``).
3. Brak dopasowania → ``None`` (w analizach grupa ``unclassified``).

To heurystyka v1 na samych nazwach z archiwum (bez danych zewnętrznych).
Mapę poprawia się wyłącznie tutaj — analizy i strona biorą poziomy z tego modułu.
"""

from __future__ import annotations

import re
import unicodedata

# (slug kraju, surowa nazwa ligi z archiwum) -> poziom ligowy w tym kraju.
_KNOWN_RAW: dict[tuple[str, str], int] = {
    # Polska: Ekstraklasa > Division 1 > Division 2 > III Liga (grupy równoległe)
    ("poland", "Ekstraklasa"): 1,
    ("poland", "Division 1"): 2,
    ("poland", "Division 2"): 3,
    ("poland", "III Liga – Group I"): 4,
    ("poland", "III Liga – Group II"): 4,
    ("poland", "III Liga – Group III"): 4,
    ("poland", "III Liga – Group IV"): 4,
    # Anglia: piramida ligowa; stepy 7/8 to ligi równoległe (Premier Division regionalne)
    ("england", "Premier League"): 1,
    ("england", "Championship"): 2,
    ("england", "League One"): 3,
    ("england", "League Two"): 4,
    ("england", "National League"): 5,
    ("england", "National League North"): 6,
    ("england", "National League South"): 6,
    ("england", "NPL Premier Division"): 7,
    ("england", "Isthmian League Premier Division"): 7,
    ("england", "Southern League Premier Central"): 8,
    ("england", "Southern League Premier South"): 8,
    # USA: MLS > USL > USL League One / MLS Next Pro (rozwojowa, poziom 3)
    ("usa", "MLS"): 1,
    ("usa", "USL"): 2,
    ("usa", "USL League One"): 3,
    ("usa", "MLS Next Pro"): 3,
    # Cypr: jedna liga w archiwum
    ("cyprus", "Cyprus League"): 1,
    # Holandia: Eredivisie to poziom 1 (reguła nazw top-lig), Eerste Divisie to poziom 2.
    ("netherlands", "Eerste Divisie"): 2,
}

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}

# Dokładne nazwy lig najwyższego poziomu dla krajów spoza jawnej mapy.
_TOP_LEAGUE_NAMES = {
    "premier league",
    "laliga",
    "liga mx",
    "ekstraklasa",
    "primera division",
    "serie a",
    "bundesliga",
    "ligue 1",
    "eredivisie",
    "primeira liga",
    "super liga",
    "chance liga",
    "fortuna liga",
    "hverlenka liga",
}


def normalize_league_name(name: str) -> str:
    """Normalizuj nazwę ligi do porównania: małe litery, bez ogonków/diakrytyków."""
    ascii_text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    ascii_text = ascii_text.replace("\u2013", " ").replace("\u2014", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", ascii_text.lower())).strip()


_KNOWN: dict[tuple[str, str], int] = {
    (slug, normalize_league_name(name)): level for (slug, name), level in _KNOWN_RAW.items()
}


def level_for_league(country_slug: str, league: str | None) -> int | None:
    """Wybierz poziom ligowy (1 = najwyższy) dla ligi w danym kraju albo None."""
    if not league or not str(league).strip():
        return None
    slug = str(country_slug or "").strip().lower()
    norm = normalize_league_name(str(league))

    known = _KNOWN.get((slug, norm))
    if known is not None:
        return known

    # Reguły uniwersalne z tokenów Division / Liga.
    match = re.search(r"\bdivision\s*(\d+)\b", norm)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(\d+)(?:st|nd|rd|th)\s+division\b", norm)
    if match:
        return int(match.group(1))
    match = re.search(r"\bliga\s+(iv|iii|ii|i|v)\b", norm) or re.search(
        r"\b(iv|iii|ii|i|v)\s+liga\b", norm
    )
    if match:
        return _ROMAN[match.group(1)]
    match = re.search(r"\bleague\s+(iv|iii|ii|i|v)\b", norm)
    if match:
        return _ROMAN[match.group(1)]
    match = re.search(r"\bserie\s+([a-d])\b", norm)
    if match:
        return {"a": 1, "b": 2, "c": 3, "d": 4}[match.group(1)]
    match = re.match(r"(\d+)\s+(liga|lig|bundesliga|division|league|divisie)\b", norm)
    if match:
        return int(match.group(1))
    if "segunda rfef" in norm:
        return 4
    if norm in {"segunda liga", "segunda division", "segunda"}:
        return 2
    match = re.search(r"\bleague\s+(\d+)$", norm)
    if match:
        return int(match.group(1))
    if norm in {"super league", "super lig", "premiership", "j league", "allsvenskan", "eliteserien"}:
        return 1
    match = re.match(r"laliga(\d+)$", norm)
    if match:
        return int(match.group(1))
    match = re.search(r"\blig(?:ue)?\s+(\d+)$", norm)
    if match:
        return int(match.group(1))

    if norm in _TOP_LEAGUE_NAMES:
        return 1
    if norm == "championship":
        return 2
    return None


def level_label(level: int | None) -> str:
    return f"L{level}" if level is not None else "unclassified"
