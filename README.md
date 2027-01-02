# DAWID — nowy system archiwum i analizy meczów

Czyste repozytorium startowe: **kod w gitcie, dane JSON wyłącznie w Tigris Storage**.

## Struktura

```text
.claude/skills/                # własne Agent Skills projektu
  tigris-match-archive/        # konwencje danych, Tigris, sekrety, QC
  model-discipline/            # walk-forward, devig, CLV, raportowanie
.github/workflows/
  test-tigris.yml              # ręczny test połączenia z CI
  inventory.yml                # ręczna inwentaryzacja bucketa + sonda schematu
  loader.yml                   # ręczny loader/normalizacja (domyślnie dry-run)
skills/README.md               # lista zewnętrznych skilli do doinstalowania
src/tigris_client.py           # klient S3 + diagnostyka połączenia
src/supabase_load.py           # load normalized/v1 -> public.matches (+ migawki kursów)
src/odds_engine.py             # devig (proportional/additive/Shin), EV, CLV, konsensus
src/backtest_engine.py         # rejestr zakładów, flat 1u, bootstrap, brama SHIP/KILL/INCUBATE
index.html                     # strona startowa (baner: Typy premium, System Builder, DataBase)
database.html                  # DataBase: mecze, tabela, Poisson, backtest, SQL (Supabase)
system-builder.html            # System Builder (w przygotowaniu)
assets/betboard-banner.jpg     # baner strony startowej
config.js                      # publiczny URL + klucz publishable (RLS tylko-odczyt)
js/vendor/                     # GSAP i sql.js dołączone lokalnie (działa bez CDN)
src/inventory.py               # inwentaryzacja (list) i sonda schematu (probe, --full-scan)
src/loader.py                  # loader/normalizator mecze/<kraj>.json -> normalized/v1/
tests/test_tigris_client.py    # testy konfiguracji bez sieci
tests/test_inventory.py        # testy inwentaryzacji/sondy bez sieci
tests/test_loader.py           # testy loadera/QC bez sieci
.env.example                   # wzór zmiennych środowiskowych
requirements.txt               # minimalne zależności (Tigris)
```

## Start (lokalnie)

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env          # uzupełnij klucze i bucket (endpoint/region z .env.example,
                              # klucze z panelu Tigris: Access Key ID = tid_..., Secret = tsec_...)
python -m src.tigris_client --config-check
python -m src.tigris_client --check
python -m src.tigris_client --check --sample-key "matches/PL/2025/results.json"
pytest -q
```

`--check` sprawdza kolejno: `list_buckets` → `head_bucket` → `list_objects_v2`
→ opcjonalnie pobranie i parsowanie jednego pliku JSON. Raport nie wypisuje
sekretów (wyświetlane jest tylko `set`/`missing`). `--config-check` nie wymaga
sieci ani pakietu boto3. Opcje `--json` (raport maszynowy) i `--no-dotenv`
(pomiń plik `.env`) działają przy obu trybach.

Kody wyjścia: `0` = OK, `1` = diagnostyka wykazała błąd połączenia,
`2` = brak wymaganej konfiguracji.

## Start (GitHub Actions)

1. Utwórz nowe repozytorium na nowym koncie i wypchnij ten katalog (bez `.env`).
   Uwaga: workflow z przyciskiem *Run workflow* pojawia się w Actions dopiero,
   gdy plik `.github/workflows/test-tigris.yml` jest na gałęzi domyślnej (`main`)
   — najpierw scal branch roboczy do `main`.
2. *Settings → Secrets and variables → Actions* → dodaj: `TIGRIS_ENDPOINT`,
   `TIGRIS_REGION`, `TIGRIS_ACCESS_KEY_ID`, `TIGRIS_SECRET_ACCESS_KEY`,
   `TIGRIS_BUCKET`, opcjonalnie `TIGRIS_PREFIX`.
   (Klucze — `TIGRIS_ACCESS_KEY_ID`, `TIGRIS_SECRET_ACCESS_KEY` — trzymaj
   w **Secrets**; pozostałe mogą być też w Variables, workflow obsługuje oba.)
3. *Actions → Test Tigris connection → Run workflow*
   (opcjonalnie podaj `prefix` i `sample_key`).

Workflow najpierw uruchamia testy jednostkowe (`pytest -q`, bez sieci),
potem `--config-check` i `--check`.

## Inwentaryzacja i sonda schematu (stan faktyczny bucketa)

Połączenie z bucketem `mecze-archiwum` jest potwierdzone w CI. Faktyczny
układ danych źródłowych (odczytujemy go, nie nadpisujemy):

- obiekty per kraj: `mecze/<kraj>.json` (np. `mecze/poland.json`, ~30 MB),
- plik per kraj to obiekt JSON: `generated_at`, `demo`, `count`, `matches[]`,
- manifest/indeks per kraj z proweniencją: `date`, `note`
  („FAZA 2 lokalnie (DE), pelne kursy --all-odds”), `origin: local-de`.

Narzędzia (`src/inventory.py`, tylko odczyt):

```bash
python -m src.inventory --list --prefix mecze/          # lista metadanych, bez pobierania treści
python -m src.inventory --probe-key mecze/poland.json   # sonda schematu jednego pliku
python -m src.inventory --probe-key mecze/poland.json --probe-key mecze/england.json --json
```

Sonda wypisuje pola/typy rekordów `matches`, podklucze pól zagnieżdżonych,
zakresy dat i niskokardynalne wartości kategoryczne — nie wypisuje rekordów.
Flaga `--full-scan` (sonda v2) skanuje **wszystkie** rekordy i dokłada:
kompletność strzelców `goals` względem FT (+ formaty minut, flagi
`penalty`/`own_goal`, nazwiska), semantykę kursów `odds/be/op` i per bukmacher
(z `be_odds_by_book`), duplikaty `source_match_id` oraz distinct
`league/stage/source` (fundament mapy poziomów).

W Actions: *Actions → Tigris inventory and schema probe → Run workflow*
(`mode=list` albo `mode=probe` + `probe_keys` + opcjonalnie `full_scan=true`)
— wymaga scalenia do `main`.

## Loader / normalizacja (`src/loader.py`)

Czyta wyłącznie źródło `mecze/<kraj>.json` + `mecze/_provenance.json` i pisze
pochodne `normalized/v1/<kraj>.json` (kanoniczne rekordy + proweniencja
z hashem SHA-256 źródła). **Domyślnie dry-run** — zapis dopiero z `--write`
i tylko dla krajów bez odrzuceń QC. Strzelcy z `goals[]` dostają flagę
kompletności (`exact/partial/missing/unplayed`) względem wyniku FT.
Duplikaty `(source, source_match_id)` są **zachowywane i oznaczane**
(`duplicate=true` dla kopii, `duplicate_index`, `duplicate_group_size`),
a nie odrzucane — zweryfikowano, że to ten sam mecz (data/drużyny/wynik)
pod różnymi etykietami ligi/etapu.

```bash
python -m src.loader --country poland --dry-run
python -m src.loader --country poland --country cyprus --dry-run
python -m src.loader --all-countries --dry-run
python -m src.loader --country poland --write   # po akceptacji dry-run
```

W Actions: *Actions → Loader normalization (dry-run default) → Run workflow*
(`countries`, opcjonalnie `all_countries=true`; `write=true` tylko świadomie).

## Analizy rozkładów (`src/analyses.py`)

Czyta wyłącznie `normalized/v1/<kraj>.json` i liczy agregaty per kraj,
per liga oraz per poziom ligowy (1X2 HT/FT, średnie gole, rozkład sumy goli,
BTTS, over/under, czyste konta, macierz HT→FT, strzelcy tylko na meczach
`exact`, pokrycie i marża/devig `be_odds`). Poziomy wybiera uniwersalny
builder `src/league_levels.py` (jawna mapa PL/EN/USA/CY + reguły z nazw lig;
brak dopasowania = `unclassified`). Domyślnie pomija kopie `duplicate=true`
(`--include-duplicates` je włącza). Raport można opublikować do brancha
`reports/analyses-<run_id>` (`publish_report=true` w workflow).

```bash
python -m src.analyses --country poland --country england
python -m src.analyses --all-countries --json
```

W Actions: *Actions → Analyses distributions (normalized/v1) → Run workflow*.

## Model pilotowy (`src/model.py`, etap 4)

Pilotaż Poisson/Dixon-Coles dla wybranej ligi albo listy lig (schemat wyboru
poniżej), wyłącznie na polach rekordu znormalizowanego. Siła ataku/obrony osobno dla
domu i wyjazdu, korekta Dixona-Colesa na niskie wyniki (rho dobierane tylko
na treningu), bez wag czasowych w v1 (jawne ograniczenie pilotażu).

Protokół walk-forward: predykcje liczone **grupami po `match_date`** —
model dla daty `d` trenuje wyłącznie na meczach sprzed `d` (okno rosnące,
refit co `refit_every` predykcji na granicy dat, start po `min_train`).
Raport zawiera zawsze z liczbą prób `n`: log-loss/Brier/accuracy modelu vs
baseline częstości z treningu vs devig kursów `be_odds` (osobno na
podzbiorze z kursami), kalibrację decylową 1X2/BTTS/over 2,5, rozbicie per
rok oraz hipotetyczną symulację zakładów flat 1u wg `edge >= próg` vs devig.
Moment zapisu kursów w rekordzie nie jest znany, więc ROI jest symulacją na
kursach z rekordu (nie dowodem przewagi przedmeczowej), a CLV raportowane
jest jako niedostępne (brak osobnych kursów zamknięcia).

```bash
python -m src.model --country england --league "Premier League"
python -m src.model --country poland --league Ekstraklasa --min-train 800 --json
```

### Wybór lig — schemat (lista → automatyczny batch)

1. **Katalog lig** z danych (`normalized/v1`): wypisuje dla każdej ligi liczbę
   meczów kwalifikujących się do pilotażu, pokrycie kursów, zakres dat,
   poziom z buildera oraz gotową specyfikację `kraj:Liga` do skopiowania.
   Bez `--country` katalog obejmuje wszystkie kraje.

   ```bash
   python -m src.model --list-leagues --country england
   # england:Premier League eligible=7393, with_odds=7393, [...] level=L1
   ```

2. **Wybór**: jedna liga przez `--country` + `--league`, albo wiele naraz
   przez powtarzalne `--league-spec "kraj:Liga"`. Batch pobiera payload kraju
   raz (cache), a błąd jednej ligi (brak pliku, za mało danych) jest
   odnotowywany w podsumowaniu i nie zatrzymuje pozostałych; kod wyjścia
   to 1, gdy którakolwiek liga się nie powiodła. Raport batcha zaczyna się
   od tabeli zbiorczej (per liga: `test_n`, log-loss modelu/baseline/rynku,
   zakłady i ROI), potem pełne raporty per liga.

   ```bash
   python -m src.model --league-spec "england:Premier League" --league-spec "poland:Ekstraklasa"
   ```

3. **W Actions** (*Actions → Model pilot Poisson/Dixon-Coles → Run workflow*):
   pole `preset` to lista rozwijana lig (m.in. `premier_league`, `ekstraklasa`,
   `top5_europe`); `preset=custom` używa własnej listy specyfikacji z pola
   `leagues` (oddzielone przecinkami, kopiuj z katalogu). Wybrane ligi lecą
   automatycznie w jednym runie; raport publikuje się wspólnie do brancha
   `reports/model-<run_id>` (`publish_report=true`).

## Ostatnie mecze — snapshot do tabeli na stronie (`src/recent_matches.py`)

Eksportuje ostatnie `--per-country` rozegrane mecze (data malejąco,
domyślnie bez `duplicate=true`) dla wybranych krajów albo wszystkich
z `normalized/v1/` jako zwarty JSON z wierszami
`[data, liga, gospodarz, gość, ht_home, ht_away, ft_home, ft_away]`.
CI publikuje snapshot do brancha `reports/matches-<run_id>`
(plik `reports/recent-matches.json`), a strona osadza go jako tabelę
wyników z wyborem kraju. Pełne archiwum JSON pozostaje wyłącznie
w Tigris Storage — snapshot niesie tylko wiersze wynikowe.

```bash
python -m src.recent_matches --all-countries --per-country 10 --json --report-out recent.json
python -m src.recent_matches --country cyprus --per-country 5
```

W Actions: *Actions → Recent matches snapshot → Run workflow*.

## Baza Supabase — mecze na żywo (`src/supabase_load.py`)

Tabela `public.matches` w Supabase (Postgres) trzyma chude wiersze meczów
z `normalized/v1` (kraj, data, liga, drużyny, HT/FT, godzina, kursy be_odds)
i zasila zapytania **na żywo** na stronie (GitHub Pages → PostgREST, klucz
`anon` + RLS tylko-odczyt). Pełne archiwum JSON zostaje w Tigris.

Pierwsze uruchomienie (jednorazowo):

1. Supabase Dashboard → *SQL Editor* → wklej treść `sql/supabase_schema.sql`
   → *Run* (tworzy tabelę, indeksy i politykę RLS select dla `anon`).
2. Repozytorium → *Settings → Secrets and variables → Actions* → dodaj:
   `SUPABASE_URL=https://<projekt>.supabase.co` oraz `SUPABASE_SERVICE_KEY`
   = klucz **service_role** (*Settings → API*). Klucz trafia tylko do CI —
   nigdy na stronę, do gita ani do logów.
3. *Actions → Supabase load → Run workflow*: najpierw test
   (`mode=dry_run`, jeden kraj, `limit_per_country=100`), potem `mode=write`
   na wszystkie kraje (~915 tys. wierszy; na darmowym planie nano chuda
   tabela + indeksy mieszczą się w limicie 500 MB — monitoruj w dashboardzie).

```bash
python -m src.supabase_load --country poland                    # dry-run
python -m src.supabase_load --country poland --write            # zapis/backfill
python -m src.supabase_load --all-countries --write             # pełny ładunek
```

Loader upsertuje po `(country, match_id)`, więc ponowne uruchomienie jest
bezpieczne (dogrywa zmiany, nie duplikuje). Domyślnie pomija
`duplicate=true`. Mecze bez wyniku FT (nierozegrane) trafiają do tabeli
tylko z `--include-unplayed` (wiersze z FT NULL i `played=false`; wymaga
migracji z `sql/supabase_schema.sql` — kolumny FT bez NOT NULL).

Duplikaty (`duplicate=true`) są wycinane z głównej tabeli — współdzielą
`match_id` z rekordem głównym, więc unikatowy indeks `(country, match_id)`
sam broni przed kolizjami. Przy `mode=write` + `write_duplicates=true`
loader zapisuje ich pełne rekordy do oddzielnych plików
`duplicates/v1/<kraj>.json` w Tigris (oryginały w `normalized/v1/` zostają
nietknięte). Weryfikacja w SQL Editorze (oczekiwane 0 wierszy):

```sql
select country, match_id, count(*) from public.matches
group by 1, 2 having count(*) > 1 limit 5;
```

## Analizy „wszystkie kraje” (`sql/analysis_views.sql`)

Tryb „Wszystkie kraje” w filtrze czyta agregaty (materialized views `agg_*`),
bo 885 tys. meczów nie mieści się w przeglądarce. Po każdym loadzie mecze
odśwież agregaty (tylko service_role):

```sql
select public.refresh_analysis();
```

Tryb pojedynczego kraju czyta pełne mecze i pokazuje wszystkie wiersze tabel
(po 200 na stronę, przycisk „Pokaż więcej”).

## Strona i tabele pochodne (Supabase)

Strona `database.html` czyta wyłącznie z Supabase (PostgREST, klucz publishable).
Tabele `odds`, `predictions`, `bet_ledger`, `team_aliases` i widok
`league_catalog` powstają z `sql/supabase_schema.sql` (ten sam plik, ponownie
uruchomiony, migruje istniejącą bazę). Zapis tych tabel wymaga klucza
service_role w CI.

Ograniczenia, które obowiązują w wynikach:

- `be_odds_by_book` nie ma znacznika momentu kursu — migawki trafiają do
  `odds` z `fetched_at` = czas pliku, `is_closing=false`. Dopóki nie ma
  kursów zamknięcia, CLV jest niedostępne (`null`), a ROI to symulacja.
- Brama decyzyjna nie wydaje SHIP/KILL przy n < 200.

## Zasady dla agenta

Zasady pracy w tym repo opisują `SKILL.md` w `.claude/skills/`
(`tigris-match-archive` — dane, sekrety, QC; `model-discipline` —
walk-forward, devig, CLV, raportowanie). Konwencje danych w skrócie:
klucze `matches/{CC}/{season}/results.json` itd., dane JSON wyłącznie
w Tigris, sekrety wyłącznie w zmiennych środowiskowych, żaden plik
danych nie trafia do gita.
