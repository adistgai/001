# Projekt „mecze z bukmachera" — 1 GB plików JSON

## Wniosek na start

**Magazyn: Tigris, prywatny bucket.** 5 GB storage + egress $0 + **bez karty**, API zgodne z S3. Twoje 1 GB zajmuje 20% limitu. Skrypt ma gotowy preset `--provider tigris` — nie musisz nic konfigurować poza kluczami.

Alternatywa z większym limitem: **Backblaze B2** (10 GB, też bez karty) — sekcja na końcu.

Czego **nie** używać do tego:

| Opcja | Dlaczego nie |
|---|---|
| **Cloudflare KV** | limit **1 GB** = dokładnie tyle, ile masz. Zero zapasu, a KV to cache, nie magazyn danych |
| **Git w repo** | blokada 100 MiB/plik, historia puchnie przy każdej aktualizacji |
| **Cloudflare Pages** | 25 MiB/plik, 20 000 plików, i **wszystko publiczne** |
| **Cloudflare D1** | 5 GB, ale limit **100 000 zapisów wierszy/dzień** — import milionów rekordów zajmie tygodnie |
| **Cloudflare R2** | działa idealnie, ale **wymaga karty** |

---

## Zanim wgrasz: 1 GB JSON to za dużo

JSON to tekst — kompresuje się wyjątkowo dobrze. Zanim cokolwiek wyślesz:

| Format | Orientacyjny rozmiar | Uwagi |
|---|---|---|
| 1 GB JSON (jak jest) | 1 000 MB | tysiące małych plików = tysiące requestów |
| **`.json.gz`** | **~120–250 MB** | 4–8× mniej, czytelne po `gunzip` |
| **Parquet** | **~80–200 MB** | kolumnowy, 10–50× szybsze zapytania, DuckDB czyta bezpośrednio |
| SQLite / DuckDB (1 plik) | ~300–500 MB | gdy chcesz JOIN-y i agregacje |

**Praktyczna zasada:** trzymaj JSON jako format wymiany/backupu, ale do analizy użyj Parquet albo jednej bazy DuckDB. Miliony małych plików JSON to najgorszy możliwy układ — wolne listowanie, wolne pobieranie, wolne zapytania.

---

## Docelowa struktura w bucketcie

Partycjonuj po dacie — to klucz do szybkiego pobierania tylko potrzebnego zakresu:

```
mecze/
├── 2023/
│   ├── 2023-01.ndjson.gz      ← cały miesiąc w jednym pliku (nie 30 osobnych!)
│   ├── 2023-02.ndjson.gz
│   └── ...
├── 2024/
│   ├── 2024-01.ndjson.gz
│   └── ...
└── _manifest.json             ← spis treści, data, sumy sha256
```

**Zasady:**
- **Jeden plik na miesiąc (lub dzień), nie na mecz.** 1 GB w 10 000 plików po 100 kB to 10 000 requestów przy pobieraniu; w 50 plikach po 20 MB to 50 requestów.
- **NDJSON** (jeden JSON na linię) zamiast tablicy — pozwala czytać strumieniowo i dopisywać bez przepisywania całości.
- **`_manifest.json`** — bez tego po pół roku nie wiesz, co masz.
- **Zera wiodące** (`01`, `02`) — sortowanie alfabetyczne = chronologiczne.

---

## Start: Tigris krok po kroku (bez karty)

### 1. Konto (1 minuta)
Wejdź na **https://storage.new** → zarejestruj się (Google / GitHub / e-mail). **Karta nie jest wymagana.**

### 2. Bucket (30 sekund)
Konsola: **https://console.storage.dev** → **Buckets → Create bucket**
- Nazwa: `mecze-archiwum`
- Access: **Private** ← dane z bukmachera nie mogą być publiczne
- Tier: **Standard**

### 3. Klucz dostępu (1 minuta)
Konsola → **Access Keys → Create access key**
- **Nadaj kluczowi dostęp do bucketa `mecze-archiwum`** — to najczęstszy błąd: klucz bez przypisanego bucketa → `AccessDenied`
- Uprawnienie: **Editor** / **ReadWrite** (odczyt + zapis)
- Skopiuj **Access Key ID** (zaczyna się od `tid_`) i **Secret** (zaczyna się od `tsec_`) — secret pokazuje się **raz**

### 4. Gdzie wpisać te wartości — plik `.env`

To **nie jest kod do wklejenia do skryptu**. To osobny **plik tekstowy o nazwie dokładnie `.env`** (kropka na początku, bez `.txt`), leżący w **katalogu głównym projektu** — tam, gdzie są `README.md`, `.env.example` i katalog `scripts/`, a **nie** w `scripts/`.

```
twoj-projekt/
├── .env              ← TEN plik tworzysz (z Twoimi wartościami)
├── .env.example      ← wzór, nie ruszaj
├── README.md
├── PROJEKT-MECZE-1GB.md
└── scripts/
    └── pack-and-upload.py
```

Zawartość pliku `.env` — podmień `...` na prawdziwe wartości z konsoli Tigris:
```env
S3_ENDPOINT=https://t3.storage.dev
S3_KEY_ID=tid_twoj_prawdziwy_klucz
S3_APP_KEY=tsec_twoj_prawdziwy_sekret
S3_BUCKET=mecze-archiwum
S3_REGION=auto
```

**Najprościej: niech skrypt utworzy plik za Ciebie** (i pokaże pełną ścieżkę):

```bash
python scripts/pack-and-upload.py --init-env --provider tigris
```

Wyjście:
```
Katalog projektu: /home/ty/twoj-projekt
Plik .env:        /home/ty/twoj-projekt/.env

✅ Utworzylem plik .env w tym miejscu:
   /home/ty/twoj-projekt/.env

Teraz otworz go i wpisz dwie wartosci z konsoli Tigris
(console.storage.dev -> Access Keys):
   S3_KEY_ID=tid_...
   S3_APP_KEY=tsec_...

Jak otworzyc:
   nano "/home/ty/twoj-projekt/.env"
```

Skrypt **nie nadpisze** istniejącego `.env` — jeśli plik już jest, tylko poda jego ścieżkę.

**Ręcznie:**

| System | Komenda |
|---|---|
| **Windows (PowerShell)** | `Copy-Item .env.example .env` — potem edytuj w Notatniku |
| **macOS / Linux** | `cp .env.example .env` — potem `nano .env` |
| **Bez terminala** | W edytorze: nowy plik → zapisz jako `.env` → wklej treść |

> ⚠️ Notatnik w Windows lubi dopisać `.txt` → wyjdzie `.env.txt` i skrypt go **nie znajdzie**. Sprawdź nazwę.

**Alternatywa bez pliku** — ustaw zmienne prosto w terminalu:

```bash
# macOS / Linux
export S3_ENDPOINT=https://t3.storage.dev
export S3_KEY_ID=tid_...
export S3_APP_KEY=tsec_...
export S3_BUCKET=mecze-archiwum
export S3_REGION=auto
```

```powershell
# Windows PowerShell
$env:S3_ENDPOINT="https://t3.storage.dev"
$env:S3_KEY_ID="tid_..."
$env:S3_APP_KEY="tsec_..."
$env:S3_BUCKET="mecze-archiwum"
$env:S3_REGION="auto"
```

**Sprawdź, czy działa** (nic nie wysyła, tylko testuje połączenie):
```bash
python scripts/pack-and-upload.py --check --provider tigris
```

Poprawne wyjście:
```
Konfiguracja:
  plik .env:   /home/ty/twoj-projekt/.env
  S3_KEY_ID    tid_...56
  S3_APP_KEY   tsec...90
  S3_BUCKET    mecze-archiwum
  endpoint:    https://t3.storage.dev
  region:      auto
  bucket:      mecze-archiwum

Test polaczenia (listowanie obiektow)...
  ✅ OK — polaczenie i uprawnienia dzialaja.
```

Jeśli zobaczysz `plik .env: NIE ZNALEZIONY` — plik jest w złym katalogu albo ma złą nazwę. Jeśli `brak biblioteki python-dotenv` — `pip install python-dotenv`.

> 🔒 **Nie wklejaj wartości z `.env` do czatu, maila ani repo.** Plik `.env` jest już w `.gitignore`, więc Git go nie wyśle. Sekret (`tsec_...`) pokazuje się w konsoli Tigris tylko raz — jeśli go zgubisz, wygeneruj nowy klucz.

> **Region musi być `auto`.** Tigris nie ma regionów — inna wartość daje `SignatureDoesNotMatch`. Endpoint `https://fly.storage.tigris.dev` też działa (starszy), ale kanoniczny to `https://t3.storage.dev` [1](https://www.tigrisdata.com/docs/web-console/).

### 5. Połączenie i wysyłka
```bash
pip install boto3 python-dotenv

# podglad — nic nie wysyla
python scripts/pack-and-upload.py --src dane/ --group month --gzip --provider tigris --dry-run

# wysylka + weryfikacja, co faktycznie lezy w bucketcie
python scripts/pack-and-upload.py --src dane/ --group month --gzip --provider tigris --upload --verify
```

`--provider tigris` sam ustawia endpoint i region (env ma priorytet, jeśli chcesz nadpisać).

### 6. Co wyląduje w bucketcie
```
mecze/2024/01/2024-01.ndjson.gz
mecze/2024/02/2024-02.ndjson.gz
_manifest.json
```

### Czego pilnować na darmowym planie Tigris

| Limit | Wartość | Czy 1 GB projektu to przekroczy? |
|---|---|---|
| Storage (Standard) | **5 GB / mies.** | ❌ nie — 1 GB, a po gzip ~150–250 MB |
| Class A (PUT, COPY, POST, LIST) | **10 000 / mies.** | ❌ nie — 12 miesięcy = 12 plików + manifest |
| Class B (GET, HEAD itd.) | **100 000 / mies.** | ❌ nie |
| Egress | **$0, bez limitu** | — |
| Karta | niewymagana | — |

⚠️ **Wąskim gardłem Tigrisa są zapisy, nie storage.** 10 000 Class A miesięcznie. Skrypt pakuje miesiąc w jeden plik → ~13 zapisów. Ale gdybyś wgrywał **każdy plik JSON osobno** (np. 10 000 plików) — wyczerpiesz cały miesięczny limit w jednym przebiegu. Dlatego batching jest tu wymogiem, nie opcją.

> Kontekst: w listopadzie 2026 Tigris został przejęty przez Dropbox. Tigris podaje oficjalnie, że dla klientów nic się nie zmienia — ten sam produkt, ceny i zero egressu.

---

## Wgranie danych (dowolny dostawca)

Gotowy skrypt: [`scripts/pack-and-upload.py`](scripts/pack-and-upload.py)

Obsługuje presety: `tigris`, `b2`, `r2`, `wasabi` — oraz dowolny inny magazyn S3 (MinIO, AWS) przez zmienne `S3_*`.

```bash
pip install boto3 python-dotenv

python scripts/pack-and-upload.py --src dane/ --group month --gzip --provider tigris --dry-run
python scripts/pack-and-upload.py --src dane/ --group month --gzip --provider tigris --upload --verify
```

Co robi skrypt:
1. Rekurencyjnie zbiera `.json`, `.jsonl`, `.ndjson`
2. Ustala datę rekordu: pole `date`/`data`/`kickoff` → data z nazwy pliku → mtime
3. Pakuje w paczki (dzień / miesiąc / rok) w formacie NDJSON + gzip
4. Liczy SHA-256 każdego pliku i buduje `_manifest.json`
5. Wysyła do wybranego magazynu i opcjonalnie weryfikuje zawartość

Alternatywa bez Pythona — rclone:
```bash
rclone config   # new remote -> s3 -> provider: Tigris/B2/Other
rclone copy ./dane remote:mecze-archiwum/mecze/2024 --progress --transfers 8
```

---

## Zapytania bez pobierania całości

**DuckDB czyta Parquet bezpośrednio po HTTP** (range requests) — nie musisz ściągać 1 GB:

```sql
-- pip install duckdb
SELECT liga, COUNT(*) AS mecze, AVG(kurs) AS sredni_kurs
FROM read_parquet('https://twoj-bucket.../mecze/2024/*.parquet')
WHERE data >= '2024-01-01'
GROUP BY liga
ORDER BY mecze DESC;
```

Dla prywatnego bucketa: wygeneruj **presigned URL** (ważny np. 1 h) i podaj go do `read_parquet`.

---

## Alternatywy: Backblaze B2

**Backblaze B2:** 10 GB zawsze darmowe, **bez karty**, API S3, operacje Class A/B/C bez opłat. Egress darmowy do **3×** średniej pojemności miesięcznie.

### Konfiguracja B2 (~5 minut)

1. **Rejestracja:** https://www.backblaze.com/cloud-storage — bez karty
2. **Buckets → Create a Bucket**
   - Name: `mecze-archiwum`
   - **Files in Bucket are: Private**
   - Encryption: **Enable** (SSE-B2, darmowe)
3. **Application Keys → Add a New Application Key**
   - Allow access to: **tylko ten bucket**
   - Type: **Read and Write**
   - Skopiuj `keyID` i `applicationKey` (klucz pokazuje się **raz**)
4. **Endpoint** z panelu, np. `https://s3.eu-central-003.backblazeb2.com`

```env
S3_ENDPOINT=https://s3.eu-central-003.backblazeb2.com
S3_KEY_ID=...
S3_APP_KEY=...
S3_BUCKET=mecze-archiwum
S3_REGION=eu-central-003
```

```bash
python scripts/pack-and-upload.py --src dane/ --group month --gzip --provider b2 --upload --verify
```

> `region` musi odpowiadać endpointowi (np. `eu-central-003`), inaczej S3 zwróci `AuthorizationHeaderMalformed`.

### Czy B2 ma tylko 14 dni trial? — sprawdź, co widziałeś

Backblaze ma **dwa różne produkty** i tylko jeden jest trialem:

| Produkt | Warunki | Trial? |
|---|---|---|
| **B2 Cloud Storage** | **pierwsze 10 GB zawsze darmowe**, bez karty, bez daty końca | ❌ **nie** |
| **Backblaze Computer Backup** | 15 dni testu, potem płatność albo **usunięcie danych** | ✅ tak |
| **Wasabi Hot Cloud Storage** | 10 GB / **14 dni** (freemail) lub 100 GB / 30 dni | ✅ tak |
| **Bunny Storage** | **14 dni**, bez karty | ✅ tak |

Strona B2 nadal podaje „First 10 GB storage is always free" — to **stały limit konta, nie trial** [2](https://www.backblaze.com/cloud-storage/pricing). Serwisy porównawcze z 1 stycznia 2027 klasyfikują B2 jako „10 GB ongoing" [3](https://www.cloudspress.com/free-object-storage/).

> Licznik „14 dni" w panelu = prawie na pewno **Wasabi** albo **Backblaze Computer Backup**. W Backblaze wybierz produkt **B2 Cloud Storage**.

### Inne opcje

| Opcja | Darmowo | Karta | Uwaga |
|---|---|---|---|
| **Tigris** | 5 GB, egress $0 | ❌ | ⭐ start tutaj |
| **Backblaze B2** | 10 GB, egress 3× | ❌ | największy darmowy storage |
| Cloudflare R2 | 10 GB, egress $0 | ✅ | wymaga karty |
| GitHub Releases | 2 GiB/plik, transfer bez limitu | ❌ | tylko publiczne — nie dla tych danych |

---

## Ile to realnie kosztuje

**Tigris (plan darmowy):**

| Pozycja | Darmowy limit | Twoje zużycie |
|---|---|---|
| Storage Standard | 5 GB/mies. | 1 GB (lub ~150 MB po gzip) ✅ |
| Class A (zapisy) | 10 000/mies. | ~13 ✅ |
| Class B (odczyty) | 100 000/mies. | ✅ |
| Egress | $0 bez limitu | ✅ |
| Karta | niewymagana | — |

Powyżej darmowego: storage $0.02/GB/mies., zapisy $0.005/1000.

**Backblaze B2 (dla porównania):** 10 GB free, potem $6.95/TB/mies., egress ponad 3× → $0.01/GB.

---

## Dwie uwagi, które warto znać

**1. Regulamin bukmachera.** Kursy zebrane ze strony bukmachera są zwykle objęte ToS zakazującym scrapingu i redystrybucji, a w UE dochodzą prawa sui generis do bazy danych. Własna analiza to szara strefa, ale **publiczne udostępnienie** zebranych kursów to realne ryzyko. Dlatego bucket **prywatny**, nie GitHub publiczny.

**2. Bucket to nie backup.** Trzymaj drugą kopię — zaszyfrowany `.tar.gz` + `sha256` gdzie indziej (dysk, prywatne repo).

---

## Linki

- Tigris — rejestracja: https://storage.new
- Tigris — konsola: https://console.storage.dev
- Tigris — cennik i darmowy limit: https://www.tigrisdata.com/pricing/
- Tigris — dokumentacja konsoli: https://www.tigrisdata.com/docs/web-console/
- Backblaze B2 — cennik: https://www.backblaze.com/cloud-storage/pricing
- boto3 (S3): https://boto3.amazonaws.com/v1/documentation/api/latest/guide/s3.html
- DuckDB — Parquet po HTTP: https://duckdb.org/docs/guides/network_cloud_storage/overview
- rclone + S3: https://rclone.org/s3/
