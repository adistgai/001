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
    # Kolejne iteracje buildera (2027-01-01): znane ligi spoza PL/EN/USA/CY,
    # wypisane z listy unclassified raportu all-countries. Poziom wynika z piramidy
    # danej ligi (nazwy własne/marki sponsorów bez generycznej reguły).
    ("argentina", "Torneo Betano"): 1,
    ("argentina", "Primera B"): 3,
    ("argentina", "Primera C"): 4,
    ("argentina", "Torneo Federal"): 3,
    ("colombia", "Liga Aguila"): 1,
    ("colombia", "Torneo Aguila"): 2,
    ("russia", "FNL"): 2,
    ("belgium", "Jupiler League"): 1,
    ("belgium", "Proximus League"): 2,
    ("sweden", "Superettan"): 2,
    ("norway", "OBOS-Ligaen"): 2,
    ("israel", "Ligat Ha Al"): 1,
    ("israel", "Leumit League"): 2,
    ("south-africa", "Betway Premiership"): 1,
    ("south-africa", "Motsepe Foundation Championship"): 2,
    ("bulgaria", "Efbet League"): 1,
    ("bulgaria", "Vtora Liga"): 2,
    ("hungary", "NB I"): 1,
    ("hungary", "NB II"): 2,
    ("bolivia", "Division Profesional"): 1,
    ("ireland", "Premier Division"): 1,
    ("finland", "Veikkausliiga"): 1,
    ("finland", "Ykkonen"): 2,
    ("austria", "Tipico Bundesliga"): 1,
    ("nigeria", "NPFL"): 1,
    ("scotland", "Premiership"): 1,
    ("scotland", "League One"): 3,
    ("scotland", "League Two"): 4,
    ("guatemala", "Liga Nacional"): 1,
    ("iran", "Persian Gulf Pro League"): 1,
    ("iran", "Azadegan League"): 2,
    ("luxembourg", "BGL Ligue"): 1,
    ("bosnia-and-herzegovina", "WWIN Liga BiH"): 1,
    ("bosnia-and-herzegovina", "Prva Liga – RS"): 2,
    ("bosnia-and-herzegovina", "Prva Liga – FbiH"): 2,
    ("australia", "A-League"): 1,
    ("china", "Jia League"): 2,
    ("china", "Yi League"): 3,
    ("estonia", "Meistrliiga"): 1,
    ("estonia", "Esiliiga"): 2,
    ("estonia", "Esiliiga B"): 3,
    ("singapore", "S League"): 1,
    ("czech-republic", "MSFL"): 3,
    ("czech-republic", "CFL – Group A"): 3,
    ("czech-republic", "CFL – Group B"): 3,
    ("croatia", "HNL"): 1,
    ("croatia", "Prva NL"): 2,
    ("croatia", "Druga NL"): 3,
    ("iceland", "Besta deild karla"): 1,
    ("slovenia", "Prva Liga"): 1,
    ("slovenia", "2 SNL"): 2,
    ("ukraine", "Persha Liga"): 2,
    ("serbia", "Prva Liga"): 2,
    ("iraq", "Stars League"): 1,
    ("saudi-arabia", "Saudi Professional League"): 1,
    ("cameroon", "Elite One"): 1,
    ("lithuania", "A Lyga"): 1,
    ("lithuania", "I Lyga"): 2,
    ("morocco", "Botola Pro"): 1,
    ("morocco", "Botola 2"): 2,
    ("latvia", "Virsliga"): 1,
    ("latvia", "Nakotnes liga"): 2,
    ("vietnam", "V League"): 1,
    ("oman", "Professional League"): 1,
    ("montenegro", "Prva Crnogorska Liga"): 1,
    ("georgia", "Crystalbet Erovnuli Liga"): 1,
    ("india", "ISL"): 1,
    ("india", "I-League"): 2,
    ("albania", "Abissnet Superiore"): 1,
    ("north-macedonia", "1 MFL"): 1,
    ("angola", "Girabola"): 1,
    ("gambia", "GFA League"): 1,
    ("mali", "Premiere Division"): 1,
    ("kazakhstan", "First League"): 2,
    ("northern-ireland", "NIFL Championship"): 2,
    ("northern-ireland", "NIFL Premiership"): 1,
    ("san-marino", "Campionato Sammarinese"): 1,
    ("belarus", "Vysshaya Liga"): 1,
    ("moldova", "Divizia Nationala"): 1,
    ("cambodia", "CPL"): 1,
    ("andorra", "Primera Divisio"): 1,
    ("canada", "Canadian Premier League"): 1,
    ("myanmar", "National League"): 1,
    ("azerbaijan", "I Liqa"): 2,
    ("philippines", "PFL"): 1,
    ("macao", "Elite League"): 1,
    ("mexico", "Liga de Expansion MX"): 2,
    ("tanzania", "Ligi Kuu Bara"): 1,
    ("costa-rica", "Liga de Ascenso"): 2,
    ("united-arab-emirates", "UAE League"): 1,
    ("netherlands", "Tweede Divisie"): 3,
    ("paraguay", "Division Intermedia"): 2,
    ("panama", "LPF"): 1,
    ("israel", "Liga Alef North"): 3,
    ("israel", "Liga Alef South"): 3,
    ("nicaragua", "Liga Primera"): 1,
    ("dominican-republic", "LDF"): 1,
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

    # Reguły zależne od kraju (te same słowa znaczą inny poziom w innej piramidzie).
    if slug == "germany" and norm.startswith("regionalliga"):
        return 4
    if slug == "austria" and norm.startswith("regionalliga"):
        return 3
    if slug == "switzerland" and norm == "promotion league":
        return 3
    if slug == "finland" and norm.startswith("kakkonen"):
        return 3
    if slug == "portugal" and norm.startswith("campeonato de portugal"):
        return 4
    if slug == "australia" and norm.startswith("npl"):
        return 2
    if slug == "australia" and norm.endswith("league one"):
        return 3
    # Australijskie ligi stanowe grają poniżej NPL (poziom 3).
    if slug == "australia" and ("state league" in norm or norm.endswith("premier league")):
        return 3
    if slug == "new-zealand" and norm.startswith("football championship"):
        return 2
    if slug == "finland" and norm.startswith("ykkosliiga"):
        return 2
    if slug == "honduras" and norm.startswith("liga nacional"):
        return 1

    # Hiszpania: Primera RFEF = 3, Segunda RFEF = 4 (niżej), Tercera RFEF = 5.
    if norm.startswith("primera rfef"):
        return 3
    if norm.startswith("tercera rfef"):
        return 5
    # Francja: National = 3, National 2 = 4, National 3 = 5.
    if norm == "national":
        return 3
    match = re.match(r"national\s+(\d+)\b", norm)
    if match:
        return int(match.group(1)) + 2
    # Primera B (Argentyna/Chile/Kolumbia) = poziom 2.
    if re.match(r"primera b\b", norm):
        return 2
    if norm == "challenge league":
        return 2
    if norm == "superliga":
        return 1
    match = re.match(r"j(\d)\s+league$", norm)
    if match:
        return int(match.group(1))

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
    match = re.search(r"\bli(?:ga|gue)?\s+(\d+)$", norm) or re.search(r"\b(?:ligue|liga)\b.*\s(\d+)$", norm)
    if match:
        return int(match.group(1))

    if norm in _TOP_LEAGUE_NAMES:
        return 1
    if norm == "championship":
        return 2
    return None


def level_label(level: int | None) -> str:
    return f"L{level}" if level is not None else "unclassified"
