# Projekt „mecze z bukmachera" — 1 GB plików JSON

## Wniosek na start

**Magazyn: Backblaze B2, prywatny bucket.** 10 GB za darmo, **bez karty**, API zgodne z S3 (ten sam kod co R2), operacje API bez opłat. Twoje 1 GB zajmuje 10% darmowego limitu — jest zapas na historię i wersje.

Czego **nie** używać do tego:

| Opcja | Dlaczego nie |
|---|---|
| **Cloudflare KV** | limit **1 GB** = dokładnie tyle, ile masz. Zero zapasu, a KV to cache (eventualna spójność), nie magazyn danych |
| **Git w repo** | blokada 100 MiB/plik, historia puchnie przy każdej aktualizacji |
| **Cloudflare Pages** | 25 MiB/plik, 20 000 plików, i **wszystko publiczne** — nie dla danych z bukmachera |
| **Cloudflare D1** | 5 GB, ale limit **100 000 zapisów wierszy/dzień** — import milionów rekordów zajmie tygodnie |
| **Cloudflare R2** | działa idealnie, ale **wymaga karty** |

---

## Zanim wgrasz: 1 GB JSON to za dużo

JSON to tekst — kompresuje się wyjątkowo dobrze. Zanim cokolwiek wyślesz:

| Format | Orientacyjny rozmiar | Uwagi |
|---|---|---|
| 1 GB JSON (jak jest) | 1 000 MB | tysiące małych plików = tysiące requestów |
| **`.json.gz`** | **~120–250 MB** | 4–8× mniej, czytelne po `gunzip` |
| **Parquet** | **~80–200 MB** | kolumnowy, **10–50× szybsze zapytania**, DuckDB czyta bezpośrednio |
| SQLite / DuckDB (1 plik) | ~300–500 MB | gdy chcesz robić JOIN-y i agregacje |

**Praktyczna zasada:** trzymaj JSON jako format wymiany/backupu, ale do analizy użyj Parquet albo jednej bazy DuckDB. Miliony małych plików JSON to najgorszy możliwy układ — wolne listowanie, wolne pobieranie, wolne zapytania.

---

## Docelowa struktura w buckecie

Partycjonuj po dacie — to klucz do szybkiego pobierania tylko potrzebnego zakresu:

```
mecze/
├── 2023/
│   ├── 01.json.gz          ← cały miesiąc w jednym pliku (nie 30 osobnych!)
│   ├── 02.json.gz
│   └── ...
├── 2024/
│   ├── 01.json.gz
│   └── ...
└── _manifest.json           ← co jest w środku, kiedy wygenerowane, suma kontrolna
```

**Zasady:**
- **Jeden plik na miesiąc (lub dzień), nie na mecz.** 1 GB w 10 000 plików po 100 kB to 10 000 requestów przy pobieraniu; w 50 plikach po 20 MB to 50 requestów.
- **NDJSON** (jeden JSON na linię) zamiast tablicy JSON — pozwala czytać strumieniowo i dopisywać bez przepisywania całości.
- **`_manifest.json`** — spis treści + `sha256`. Bez tego po pół roku nie wiesz, co masz.
- **Nazwy z zerami wiodącymi** (`01`, `02`) — żeby sortowanie alfabetyczne = sortowanie chronologiczne.

---

## Konfiguracja B2 (bez karty, ~5 minut)

1. **Rejestracja:** https://www.backblaze.com/cloud-storage — bez karty
2. **Buckets → Create a Bucket**
   - Name: `mecze-archiwum`
   - **Files in Bucket are: Private** ← ważne
   - Encryption: **Enable** (SSE-B2, darmowe)
3. **Application Keys → Add a New Application Key**
   - Allow access to: **tylko ten bucket**
   - Type: **Read and Write**
   - Skopiuj `keyID` i `applicationKey` (klucz pokazuje się **raz**)
4. **Endpoint** znajdziesz w szczegółach bucketa, np. `https://s3.eu-central-003.backblazeb2.com`

Do `.env` (NIE do czatu, NIE do Gita):
```env
S3_ENDPOINT=https://s3.eu-central-003.backblazeb2.com
S3_KEY_ID=...
S3_APP_KEY=...
S3_BUCKET=mecze-archiwum
S3_REGION=eu-central-003
```

> `region` musi odpowiadać temu z endpointu (np. `eu-central-003`), inaczej S3 zwróci błąd `AuthorizationHeaderMalformed`.
> Skrypt akceptuje też stare nazwy `B2_*` — i **dowolny** magazyn S3-compatible (Tigris, R2, MinIO, Wasabi). Wystarczy podmienić `S3_ENDPOINT`.

---

## Wgranie danych

Gotowy skrypt: [`scripts/pack-and-upload.py`](scripts/pack-and-upload.py)

```bash
pip install boto3
export $(grep -v '^#' .env | xargs)   # albo użyj python-dotenv

# 1. Najpierw zobacz, co by wysłał (nic nie wysyła)
python scripts/pack-and-upload.py --src dane/ --dry-run

# 2. Pakuj miesiącami, gzip, wyślij
python scripts/pack-and-upload.py --src dane/ --group month --gzip --upload
```

Albo ręcznie przez rclone (najprostsze dla całego katalogu):
```bash
rclone config   # new remote -> b2 -> keyID + appKey
rclone copy ./dane b2:mecze-archiwum/mecze/2024 --progress --transfers 8
```

---

## Zapytania bez pobierania całości

**DuckDB czyta Parquet bezpośrednio z HTTP** (z range requests) — nie musisz ściągać 1 GB:

```sql
-- instalacja: pip install duckdb
SELECT liga, COUNT(*) AS mecze, AVG(kurs_gospodarz) AS sredni_kurs
FROM read_parquet('https://twoj-bucket.s3.eu-central-003.backblazeb2.com/mecze/2024/*.parquet')
WHERE data >= '2024-01-01'
GROUP BY liga
ORDER BY mecze DESC;
```

Dla prywatnego bucketa: wygeneruj **presigned URL** (ważny np. 1 h) i podaj go do `read_parquet`.

---

## „B2 ma tylko 14 dni trial" — sprawdź, co dokładnie widziałeś

To najczęstsze nieporozumienie: **Backblaze ma dwa różne produkty** i tylko jeden jest trialem.

| Produkt | Warunki | Czy jest trial? |
|---|---|---|
| **B2 Cloud Storage** (to, o czym mówimy) | **pierwsze 10 GB zawsze darmowe**, bez karty, bez daty końca | ❌ **nie** — stały darmowy limit |
| **Backblaze Computer Backup** (backup laptopa) | 15 dni testu, potem płatność albo **usunięcie danych** | ✅ tak |
| **Wasabi Hot Cloud Storage** | 10 GB / **14 dni** (freemail) lub 100 GB / 30 dni | ✅ tak — to najpewniej to widziałeś |
| **Bunny Storage** | **14 dni** trial, bez karty | ✅ tak |

Oficjalna strona B2 (stan na 30–31.12.2026 i 1.01.2027) nadal podaje: *„First 10 GB storage is always free"* — to **stały limit konta, nie trial** [1](https://www.backblaze.com/cloud-storage/pricing). Serwisy porównawcze z 1 stycznia 2027 również klasyfikują B2 jako „10 GB ongoing" [2](https://www.cloudspress.com/free-object-storage/).

> Jeśli w panelu widzisz licznik „14 dni" — prawie na pewno jesteś w **Wasabi** albo w **Backblaze Computer Backup**, nie w B2 Cloud Storage. W Backblaze wybierz produkt **B2 Cloud Storage**, nie „Computer Backup".

### Jeśli i tak nie chcesz ryzykować: Tigris

**Tigris** to alternatywa o niemal identycznym profilu: **5 GB za darmo, bez karty, egress $0**, API S3. Twoje 1 GB mieści się z zapasem.

```env
S3_ENDPOINT=https://fly.storage.tigris.dev
S3_KEY_ID=...
S3_APP_KEY=...
S3_BUCKET=mecze-archiwum
S3_REGION=auto
```

Rejestracja: https://www.tigrisdata.com/ — bez karty. **Ten sam skrypt działa bez zmian** — zmieniasz tylko endpoint w `.env`.

## Ile to realnie kosztuje

| Pozycja | Darmowy limit B2 | Twoje zużycie |
|---|---|---|
| Przechowywanie | 10 GB | 1 GB (albo ~150 MB po gzip) ✅ |
| Operacje API (Class A/B/C) | bez opłat | tysiące ✅ |
| Egress (pobieranie) | do **3×** średniej pojemności miesięcznie | ~3 GB/mies. przy 1 GB ✅ |
| Karta | **niewymagana** | — |

⚠️ Jedyny realny limit: **egress do 3× pojemności**. Przy 1 GB zapisanym możesz za darmo pobrać ~3 GB/mies. Powyżej: $0.01/GB. Jeśli będziesz często pobierać całość — trzymaj lokalną kopię, nie ściągaj za każdym razem.

---

## Dwie uwagi, które warto znać

**1. Regulamin bukmachera.** Dane kursowe zbierane ze strony bukmachera są zwykle objęte ToS zakazującym scrapingu i redystrybucji, a w UE dochodzą prawa do bazy danych (sui generis). Do własnej analizy to szara strefa, ale **publiczne udostępnienie zebranych kursów** (np. publiczne repo albo publiczny bucket) to realne ryzyko. Dlatego: **bucket prywatny**, nie GitHub publiczny.

**2. Kopia zapasowa.** Bucket to nie backup. Trzymaj drugą kopię — np. zaszyfrowany release w prywatnym repo GitHuba albo dysk lokalny. 1 GB to jeden `.tar.gz` + `sha256`.

---

## Linki

- Backblaze B2 — rejestracja: https://www.backblaze.com/cloud-storage
- B2 — S3-compatible API: https://www.backblaze.com/docs/cloud-storage-s3-compatible-api
- B2 — cennik / darmowy limit: https://www.backblaze.com/cloud-storage/pricing
- boto3 (S3): https://boto3.amazonaws.com/v1/documentation/api/latest/guide/s3.html
- DuckDB — Parquet po HTTP: https://duckdb.org/docs/guides/network_cloud_storage/overview
- rclone + B2: https://rclone.org/b2/
