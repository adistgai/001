# Skills

## Skille projektowe (w repo)

Własne, wersjonowane reguły pracy agenta w tym repozytorium żyją w
[`.claude/skills/`](../.claude/skills/) i są committowane razem z kodem:

| Skill | Ścieżka | Zakres |
|---|---|---|
| `tigris-match-archive` | `.claude/skills/tigris-match-archive/SKILL.md` | Tigris Storage: układ kluczy, format JSON, sekrety, QC danych |
| `model-discipline` | `.claude/skills/model-discipline/SKILL.md` | Walk-forward, devig, EV/CLV, kalibracja, raportowanie wyników |

## Skille zewnętrzne (GitHub) — krótka lista kandydatów

Poniższe źródła przeanalizowano (stan na 2027-01-01), ale **żaden skill
zewnętrzny nie jest jeszcze doinstalowany ani skopiowany do repo**.
Przed użyciem każdego: przeczytaj `SKILL.md` i skrypty, sprawdź licencję,
doinstaluj tylko wybrane foldery (projektowo do `.claude/skills/` albo
globalnie do katalogu skilli swojego agenta), nigdy całych katalogów.

| Źródło | Skille / zakres | Etap DAWID-a | Status |
|---|---|---|---|
| [asimcreative/data-analysis-skills](https://github.com/asimcreative/data-analysis-skills) | `dataset-provenance-check`, `exploratory-analysis-plan`, `honest-chart-design`, `findings-report-writing`, `hypothesis-test-chooser` (pakiet 18 skilli analizy danych) | Loader/QC, EDA, raportowanie | kandydat — do przeglądu |
| [tanster1234/sports-betting-agent](https://github.com/tanster1234/sports-betting-agent) | 11 skilli + pakiet `betlab`: devig (5 metod), EV, Kelly, CLV, backtester bez look-ahead, ledger, raporty | Silnik kursów, backtest | kandydat — brać formuły/wzorce testów po weryfikacji (fokus USA, autor ostrzega o przewadze linii zamknięcia) |
| [nhouseholder/nicks-claude-code-superpowers](https://skills.lc/nhouseholder/nicks-claude-code-superpowers/nhouseholder-nicks-claude-code-superpowers-skills-sports-betting-intelligence-skill-md) | `sports-betting-intelligence`: CLV, test z, wymagane próby, bramy SHIP/KILL/INCUBATE | Walidacja edge’a (metodologia) | kandydat — tylko metodologia |
| [holtzy/dataviz-skills](https://github.com/holtzy/dataviz-skills) | `matplotlib`, `roast-my-chart`, `new-dataviz-project` (wizualizacje danych) | Dashboard/raporty graficzne | kandydat — etap dashboardu |
| [lingzhi227/agent-research-skills](https://github.com/lingzhi227/agent-research-skills/blob/main/skills/data-analysis/SKILL.md) | `data-analysis`: statystyka z przeglądem kodu w 4 rundach (p-value, effect size, CI) | Model/statystyka | kandydat — klimat akademicki |
| [IceCool30/match-prediction-engine](https://github.com/IceCool30/match-prediction-engine) | `match-prediction-engine` + `poisson_model.py` (Poisson + Dixon-Coles, EV) | Model (referencja obliczeń) | kandydat — referencja, nie zależność |
| [anthropics/skills](https://github.com/anthropics/skills) | Oficjalne skille przykładowe Anthropic (format `SKILL.md`, dokumenty, testowanie) | Format/podstawa | tylko referencja formatu |

Katalogi do dalszego przeglądania (nie instalować hurtowo):
[kodustech/awesome-agent-skills](https://github.com/kodustech/awesome-agent-skills),
[uhub/awesome-agent-skills](https://github.com/uhub/awesome-agent-skills).

Zasady dopisywania: dokładna nazwa + URL źródła, **zweryfikowana licencja**,
plik `SKILL.md` przeczytany przed instalacją oraz jedno zdanie, do którego
etapu DAWID-a skill pasuje (loader → model → silnik kursów → dashboard).
