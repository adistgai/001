---
name: tigris-match-archive
description: Konwencje archiwum meczów DAWID w Tigris Storage (S3-compatible) — układ kluczy, format JSON, sekrety, QC i bezpieczne operacje na danych. Użyj zawsze, gdy pracujesz z loaderem/normalizacją, pobieraniem lub zapisem danych meczowych/kursowych, konfiguracją TIGRIS_* albo diagnostyką połączenia.
---

# Tigris Match Archive — konwencje DAWID

## Zasada nadrzędna

**Kod jest w gitcie, dane JSON wyłącznie w Tigris Storage.**

- Do repozytorium trafiają tylko: kod, testy, konfiguracja (bez sekretów),
  dokumentacja i `.env.example`.
- Nigdy nie commituj: plików `.env`, zrzutów JSON, CSV z danymi meczowymi,
  sekretów, kluczy API ani surowych odpowiedzi dostawców danych.
- W `.gitignore` trzymaj co najmniej `.env`, `.venv/`, `__pycache__/`
  i lokalne katalogi danych (jeśli się pojawią wyłącznie jako cache).

## Sekrety i konfiguracja

- Konfiguracja wyłącznie przez zmienne środowiskowe:
  `TIGRIS_ENDPOINT`, `TIGRIS_REGION`, `TIGRIS_ACCESS_KEY_ID`,
  `TIGRIS_SECRET_ACCESS_KEY`, `TIGRIS_BUCKET`, opcjonalnie `TIGRIS_PREFIX`.
- Lokalnie: `.env` (niewersjonowany). W GitHub Actions: *Settings → Secrets
  and variables → Actions*. Klucze trzymaj w **Secrets**, nie w Variables.
- Sekrety **nigdy** nie trafiają do: logów, raportów diagnostycznych,
  README, commitów, komunikatów błędów ani treści plików w repo.
  Raporty pokazują co najwyżej `set`/`missing`.
- `src/tigris_client.py` importuje `boto3` leniwie. `--config-check` działa
  bez sieci i bez boto3; testy wstrzykują fake klienta S3 — nie pisz testów
  wymagających prawdziwego Tigris ani prawdziwych kluczy.

## Układ kluczy (bucket)

Klucz = ścieżka S3, zawsze z `/`, bez wiodącego `/`, małe litery dla
krajów/lig/źródeł, sezon jako rok startu (np. `2025` = sezon 2025/26):

```text
matches/{CC}/{season}/results.json      # np. matches/PL/2025/results.json
matches/{CC}/{season}/fixtures.json     # nadchodzące mecze tej ligi/sezonu
matches/{CC}/{season}/teams.json        # słownik drużyn tej ligi/sezonu
odds/{book}/{CC}/{season}/YYYY-MM-DD.json
raw/{source}/{CC}/{season}/YYYY-MM-DD.json   # surowe pobranie, przed normalizacją
models/{model}/{version}/predictions/{CC}/{season}/YYYY-MM-DD.json
```

- `{CC}` = kod kraju ISO 3166-1 alfa-2 (PL, EN, DE, ES, IT, FR…),
  `{season}` = rok rozpoczęcia sezonu, `{book}` = stabilny identyfikator
  bukmachera małą literą (bez spacji).
- Jeden plik = jeden logiczny zbiór na sezon (lub dzień dla odds/raw).
  Nie zapisuj „całego archiwum” w jednym kluczu.
- Nadpisanie klucza jest dozwolone tylko dla plików pochodnych
  (normalizacja, predykcje); surowe pobrania (`raw/`) są append-only —
  nowy fetch = nowy plik z datą, nigdy nadpisanie historii.
- Zapisy pochodne muszą być idempotentne: ponowne uruchomienie loadera
  dla tego samego zakresu daje ten sam klucz i tę samą treść (poza
  świadomymi polami typu `fetched_at`).

## Stan faktyczny archiwum źródłowego (odkryty 2027-01-01)

Bucket `mecze-archiwum` (połączenie potwierdzone w CI, runy `test-tigris`)
nie trzyma jeszcze danych w docelowym układzie powyżej — faktyczny stan:

- prefiks `mecze/`, jeden obiekt per kraj: `mecze/<slug>.json`
  (np. `mecze/poland.json`, ~29,91 MB, `application/json`),
- plik per kraj = obiekt JSON o kluczach `generated_at`, `demo`, `count`,
  `matches[]` (pełne kursy),
- manifest/indeks per kraj (slug jak w kluczach obiektów, m.in. osobne
  `england`/`scotland`/`wales`/`usa`): `date` (2026-12-30 / 2026-12-31),
  `note` = „FAZA 2 lokalnie (DE), pelne kursy --all-odds”,
  `origin` = `local-de`.

Traktuj ten układ jako **surową warstwę wejściową (read-only)**: inwentaryzacja
i sonda schematu idą przez `src/inventory.py` (`--list` bez pobierania treści,
`--probe-key` dla schematu `matches`, `--full-scan` = sonda v2 skanująca
wszystkie rekordy: kompletność strzelców `goals` względem FT, semantyka
kursów `odds_/be_/op_` i `be_odds_by_book` — pola `{book, home, draw, away}` —
oraz duplikaty `source_match_id`). Normalizacja zapisuje dopiero
pochodne pod docelowymi kluczami powyżej, z zachowaną proweniencją
(`generated_at` pliku + `date`/`note`/`origin` manifestu). Nigdy nie
nadpisuj obiektów `mecze/<kraj>.json` ani manifestu.

## Warstwa znormalizowana (loader)

- Loader: `src/loader.py`; wyjście v1: `normalized/v1/<kraj>.json`
  (envelope z `schema_version`, `source_key`, `source_sha256`,
  wpisem manifestu i `loader.version`; rekordy kanoniczne wg F2 w README).
- **Domyślnie dry-run.** Zapis (`--write` / workflow `write=true`) tylko po
  akceptacji raportu QC i tylko dla krajów z zerową liczbą odrzuceń.
- **Duplikaty zostają zachowane i oznaczone** (decyzja użytkownika 2027-01-01):
  drugi i kolejny rekord o tym samym `match_id` dostaje `duplicate=true`,
  a każdy rekord grupy `duplicate_index` i `duplicate_group_size`. Nie odrzucamy
  duplikatów jako błędów QC — weryfikacja wykazała, że to ten sam mecz
  (ta sama data/drużyny/wynik) pod różnymi etykietami ligi/etapu.
- Strzelcy: `goals[]` = `{player, minute, team, penalty, own_goal}` przy
  czym `minute` to string (`"9"`, `"45+2"`), `team` ∈ {`home`,`away`}.
  Każdy rekord znormalizowany niesie `scorers_completeness`
  (`exact/partial/missing/unplayed`) — FT jest wynikiem autorytatywnym,
  listy strzelców bywają częściowe (nie wolno z nich odtwarzać wyniku).
- Semantykę `be_odds`/`op_odds`/`odds` rozstrzyga sonda v2 na danych
  (pełne skany PL/EN/USA/CY), nie zgadywanie nazw pól.

## Format JSON

Każdy plik niesie `schema_version`; format listy rekordów:

```json
{
  "schema_version": 1,
  "league": "PL",
  "season": 2025,
  "source": "<dostawca>",
  "fetched_at": "2026-01-01T12:00:00Z",
  "updated_at": "2026-01-01T12:00:00Z",
  "records": [
    {
      "match_id": "PL-2025-00123",
      "date": "2025-08-02",
      "home_team": "Lech Poznań",
      "away_team": "Legia Warszawa",
      "home_goals": 2,
      "away_goals": 1
    }
  ]
}
```

- `match_id` stabilny i unikalny w obrębie ligi/sezonu — raz nadany,
  nie zmienia znaczenia; korekta wyniku = ten sam `match_id`, nowy
  `updated_at`, wpis w QC (patrz niżej), nigdy cichy overwrite bez śladu.
- Daty ISO `YYYY-MM-DD`, czasy ISO 8601 z `Z`. Wyniki `null`, gdy mecz
  jeszcze się nie odbył — nie zgaduj `0`.
- Nazwy drużyn przechowuj tak, jak podaje źródło, ale mapuj na stabilny
  słownik `teams.json` (jedna drużyna = jeden kanoniczny zapis).
- Kodowanie UTF-8, polskie znaki zapisuj wprost (nie `\uXXXX` w danych
  źródłowych). Kursy zapisuj jako liczby dziesiętne, nikdy jako stringi.

## QC przed zapisem i po zapisie

Loader/normalizacja musi raportować (i nie zapisywać przy błędzie krytycznym):

1. **Schemat:** obecne pola wymagane, typy zgodne, `schema_version` znany.
2. **Unikalność:** duplikaty `match_id` są zachowywane i oznaczane
   (`duplicate`/`duplicate_index`/`duplicate_group_size`), nie odrzucane;
   brak dwóch różnych meczów tej samej drużyny tego samego dnia w tej samej lidze.
3. **Spójność:** `season` zgodny z datą meczu, liga zgodna z prefiksem klucza,
   bramki ≥ 0 i całkowite, data nie w przyszłości dla wyników rozegranych.
4. **Kompletność:** liczba rekordów vs. oczekiwana (rundy × mecze na rundę);
   nagły spadek liczby rekordów względem poprzedniego zapisu = alarm.
5. **Round-trip:** po zapisie pobierz plik z powrotem, sparsuj JSON
   i porównaj liczbę rekordów oraz sumę kontrolną treści rekordów.

Błąd krytyczny QC ⇒ raport z przyczynami, **brak zapisu** do `matches/`.
Zapisz co najwyżej problematyczne surowe pobranie pod `raw/` i zgłoś.

## Diagnostyka połączenia

Kolejność kroków w `src/tigris_client.py --check` jest stała:
`list_buckets` → `head_bucket` → `list_objects_v2` → opcjonalnie pobranie
i parsowanie jednego pliku (`--sample-key`). Nie zmieniaj tej kolejności
bez aktualizacji testów i workflow `test-tigris.yml`.

Standardowy start weryfikacji:

```bash
python -m src.tigris_client --config-check
python -m src.tigris_client --check
python -m src.tigris_client --check --sample-key "matches/PL/2025/results.json"
```

Jeśli `--config-check` przechodzi, a `--check` pada: szukaj przyczyny
po kroku z raportu (brak bucketa widocznego na liście ≠ brak dostępu —
`head_bucket` rozstrzyga). Nigdy nie „naprawiaj” połączenia wypisaniem
kluczy do logu ani commitem sekretu do repo.
