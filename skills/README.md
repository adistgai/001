# Skills

## Skille projektowe (w repo)

Własne, wersjonowane reguły pracy agenta w tym repozytorium żyją w
[`.claude/skills/`](../.claude/skills/) i są committowane razem z kodem:

| Skill | Ścieżka | Zakres |
|---|---|---|
| `tigris-match-archive` | `.claude/skills/tigris-match-archive/SKILL.md` | Tigris Storage: układ kluczy, format JSON, sekrety, QC danych |
| `model-discipline` | `.claude/skills/model-discipline/SKILL.md` | Walk-forward, devig, EV/CLV, kalibracja, raportowanie wyników |

## Skille zewnętrzne (do doinstalowania)

Lista zewnętrznych skilli do zainstalowania na maszynie deweloperskiej
(wg potrzeb przyszłych etapów). **Nie są committowane do tego repo** —
trafiają do lokalnego/organizacyjnego katalogu skilli agenta. Status
oznacza stan na dzień spisania tej listy; zweryfikuj źródło i wersję
przed instalacją.

| Skill | Do czego | Status |
|---|---|---|
| (uzupełnić) np. skill analizy danych/statystyki sportowej | EDA, czyszczenie danych meczowych | do wybrania źródła |
| (uzupełnić) np. skill wizualizacji/dashboardów | Dashboard wyników i raportów modelu | do wybrania źródła |
| (uzupełnić) np. skill raportowania/ewaluacji modeli | Szablony raportów backtestów (walk-forward, CLV) | do wybrania źródła |

Przy dopisywaniu pozycji podaj: dokładną nazwę skilla, źródło (URL/repo),
wersję lub commit oraz jedno zdanie, do którego etapu DAWID-a pasuje
(loader → model → silnik kursów → dashboard). Nie dopisuj skilli,
z których nie zamierzamy korzystać — lista ma pozostać krótka i aktualna.
