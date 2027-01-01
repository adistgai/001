# Krok po kroku — od zera do 1 GB danych w Tigris (Windows)

Stan wyjściowy: masz już Python 3.15, biblioteki i projekt w `C:\Users\Adria\BUKI\001-arena-932ae369-001`.
Plik `.env` istnieje, ale **klucze są puste** — to jedyne, co zostało do zrobienia.

---

## KROK 1 — Unieważnij klucz, który wyciekł

1. Wejdź na https://console.storage.dev
2. **Access Keys**
3. Znajdź klucz, którego ID zaczyna się od `tid_bIIz…`
4. **Delete** / **Revoke**

> Ten klucz był wklejony do czatu, więc trzeba go spalić. Zajmuje 20 sekund.

---

## KROK 2 — Utwórz nowy klucz

1. W tej samej sekcji: **Create access key**
2. Uprawnienie: **Editor** (albo ReadWrite)
3. **Przypisz dostęp do bucketa `mecze-archiwum`** ← bez tego będzie `AccessDenied`
4. Skopiuj dwie wartości:
   - **Access Key ID** — zaczyna się od `tid_`
   - **Secret** — zaczyna się od `tsec_` (pokazuje się **tylko raz**)

---

## KROK 3 — Wejdź do folderu projektu

Otwórz PowerShell i wklej:

```powershell
cd C:\Users\Adria\BUKI\001-arena-932ae369-001
dir run.cmd
```

`dir run.cmd` musi pokazać plik. Jeśli nie pokazuje — jesteś w złym folderze.

---

## KROK 4 — Wpisz klucze do pliku .env

```powershell
notepad .env
```

W Notatniku znajdziesz takie linie — uzupełnij dwie z nich:

```env
S3_ENDPOINT=https://t3.storage.dev
S3_KEY_ID=tu_wklej_tid_...
S3_APP_KEY=tu_wklej_tsec_...
S3_BUCKET=mecze-archiwum
S3_REGION=auto
```

Zapisz: **Ctrl+S**, zamknij Notatnik.

> Nie dodawaj cudzysłowów ani spacji wokół wartości. `S3_REGION` musi zostać `auto`.

---

## KROK 5 — Sprawdź połączenie

```powershell
.\run.cmd --check --provider tigris
```

**Sukces wygląda tak:**
```
Konfiguracja:
  plik .env:   C:\Users\Adria\BUKI\001-arena-932ae369-001\.env
  S3_KEY_ID    tid_...56
  S3_APP_KEY   tsec...90
  S3_BUCKET    mecze-archiwum
  endpoint:    https://t3.storage.dev
  region:      auto

Test polaczenia (listowanie obiektow)...
  ✅ OK — polaczenie i uprawnienia dzialaja.
```

Jeśli tu jest ✅ — **konfiguracja jest skończona**. Dalej to już tylko dane.

---

## ⚠️ Sprzątanie: usuń obiekt `.env` z bucketa

Jeśli `--check` pokazał obiekt o nazwie `.env` — prawdopodobnie Twój plik konfiguracyjny trafił do chmury (razem z kluczami).

1. Konsola → **Buckets** → `mecze-archiwum`
2. Zaznacz obiekt `.env` → **Delete**

Skrypt **nigdy** nie wysyła plików `.env` ani plików zawierających `tsec_` / `tid_` / `PRIVATE KEY` — pomija je z ostrzeżeniem. Ale pliki wgrane ręcznie przez konsolę trzeba usunąć samodzielnie.

---

## KROK 6 — Wrzuć swoje pliki JSON do folderu `dane`

```powershell
mkdir dane
dir dane
```

Skopiuj tam swoje pliki JSON (przeciągnij w Eksploratorze albo `Copy-Item`). Mogą być w podfolderach — skrypt czyta rekurencyjnie.

---

## KROK 6a — Wysyłka 1:1 (bez pakowania) ← najprościej

Jeśli chcesz wgrać pliki **dokładnie tak, jak są** — jeden plik na kraj, bez zmiany nazw i bez gzip — użyj `--raw`:

```powershell
# podglad: pokaze liste plikow i rozmiar, nic nie wysle
.\run.cmd --src dane --raw --provider tigris --dry-run

# wysylka
.\run.cmd --src dane --raw --provider tigris --upload --verify
```

Co się dzieje:
- `dane\Anglia.json` → `mecze/Anglia.json` w bucketcie
- zawartość pliku **bez zmian**, nazwa bez zmian
- `Content-Type: application/json`
- podfoldery są zachowane: `dane\2024\Anglia.json` → `mecze/2024/Anglia.json`
- pliki z sekretami (`.env`, zawierające `tsec_`/`tid_`) są **pomijane**

Folder docelowy zmienisz przez `--prefix` (domyślnie `mecze`):
```powershell
.\run.cmd --src dane --raw --prefix archiwum --provider tigris --upload
```

Rozmiar: 1 GB nieskompresowanego JSON to 20% darmowego limitu Tigris (5 GB).

---

## KROK 6b — Jeśli chcesz pakować po krajach/datach

Wtedy grupowanie po datach **gubi kraj** (nazwa pliku nie trafia do rekordów). Użyj jednego z dwóch trybów:

**A. `--group country` — najprościej, zachowuje Twój układ**
```powershell
.\run.cmd --src dane --group country --gzip --provider tigris --dry-run
```
Wynik: `mecze/Anglia.ndjson.gz`, `mecze/Hiszpania.ndjson.gz`, …

**B. `--group country-year` — kraj + rok (lepsze do zapytań po dacie)**
```powershell
.\run.cmd --src dane --group country-year --gzip --provider tigris --dry-run
```
Wynik: `mecze/Anglia/2024/Anglia-2024.ndjson.gz`, …

**C. `--group month --add-source kraj` — gdy chcesz dzielić po miesiącach**
```powershell
.\run.cmd --src dane --group month --gzip --add-source kraj --provider tigris --dry-run
```
Dopisuje do każdego rekordu pole `"kraj": "Anglia"` — kraj nie przepada.

### Najpierw sprawdź strukturę plików
```powershell
.\run.cmd --src dane --inspect --limit 5
```
Pokaże dla każdego pliku: format (tablica / obiekt / NDJSON), liczbę rekordów, nazwy pól, wykrytą datę i przykładowy rekord.

---

## KROK 7 — Zobacz, co się wyśle (nic nie wysyła)

```powershell
.\run.cmd --src dane --group month --gzip --provider tigris --dry-run
```

Przykładowe wyjście:
```
Znaleziono 24310 rekordow w 24 paczkach (grupowanie: month)
  mecze/2023/01/2023-01.ndjson.gz       1012 rek.    41.20 MB
  mecze/2023/02/2023-02.ndjson.gz        980 rek.    39.80 MB
  ...

Razem: 187.40 MB w 24 plikach
Manifest: build\_manifest.json

(dry-run) Nic nie wyslano.
```

**Sprawdź dwie rzeczy:** liczbę rekordów (czy zgadza się z Twoimi danymi) i rozmiar po gzip (1 GB JSON → zwykle 150–250 MB).

---

## KROK 8 — Wyślij

```powershell
.\run.cmd --src dane --group month --gzip --provider tigris --upload --verify
```

Zobaczysz:
```
Wysylam do s3://mecze-archiwum ...
  ✅ mecze/2023/01/2023-01.ndjson.gz
  ✅ mecze/2023/02/2023-02.ndjson.gz
  ...
  ✅ _manifest.json

Weryfikacja — co lezy w buckecie pod 'mecze/':
  mecze/2023/01/2023-01.ndjson.gz        41.20 MB
  ...
Razem w chmurze: 25 plikow, 187.40 MB
```

Sekcja „Weryfikacja" to potwierdzenie, że pliki **naprawdę są** w Tigris — nie tylko że skrypt nie zgłosił błędu.

---

## KROK 9 — Sprawdź w konsoli (opcjonalnie)

https://console.storage.dev → **Buckets** → `mecze-archiwum` → powinny być pliki `mecze/…`

---

## Gdy coś nie działa

| Komunikat | Co zrobić |
|---|---|
| `brakuje zmiennych srodowiskowych: S3_KEY_ID` | krok 4 — linie w `.env` są nadal puste |
| `AccessDenied` | klucz nie ma przypisanego bucketa — patrz sekcja niżej |
| `SignatureDoesNotMatch` | zły sekret **albo** `S3_REGION` nie jest `auto` |
| `InvalidAccessKeyId` | klucz usunięty albo ID i sekret zamienione miejscami |
| `NoSuchBucket` | literówka w `S3_BUCKET` — musi być `mecze-archiwum` |
| `SSLError` / `ConnectionError` | VPN, firewall, antywirus — wyłącz VPN i spróbuj |
| `.env.txt` zamiast `.env` | `Rename-Item .env.txt .env` |
| `can't open file '...[pack-and-upload.py](http://...)'` | wkleiły się nawiasy z czatu — wpisz `run.cmd` sam |

---

## `AccessDenied` — co zrobić dokładnie

Ten błąd znaczy: **połączenie działa, ale klucz nie ma praw do tego bucketa.** Trzy możliwe przyczyny:

**1. Klucz nie ma przypisanego bucketa (najczęściej)**

To znane zachowanie Tigrisa: klucz utworzony **bez wskazania bucketu** wygląda poprawnie (dobre `tid_`, dobry endpoint), ale ma **zero uprawnień** — każda operacja kończy się `AccessDenied`.

**Gdzie to naprawić — dokładne ścieżki w konsoli:**

| Strona | Ścieżka w URL |
|---|---|
| Access keys | `https://console.storage.dev/<TWOJA_ORG>/accesskeys` |
| IAM policies | `https://console.storage.dev/<TWOJA_ORG>/iampolicy` |
| Buckets | `https://console.storage.dev/<TWOJA_ORG>/buckets` |

`<TWOJA_ORG>` to identyfikator zaczynający się od `to_` — jest w adresie każdej strony konsoli.

**Wariant A — rola na buckecie:**
- **Access keys** → kliknij swój klucz (`tid_...`) → otworzy się **Key Details**
- Dodaj rolę: bucket **`mecze-archiwum`** + **Editor** → **Save**

**Wariant B — nowy klucz z bucketem:**
- **Access keys** → **Create New Access Key +**
- Name: `mecze-upload`, Permissions: **Editor**, Buckets: **`mecze-archiwum`**
- Create → skopiuj `tid_...` i `tsec_...`

**Wariant C — IAM policy (gdy A i B nie pomogą):**
- **IAM policies** → **Create New IAM Policy +** → **JSON Editor** → wklej:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "AllowListingBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::mecze-archiwum"
    },
    {
      "Sid": "AllowReadWriteObjects",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::mecze-archiwum/*"
    }
  ]
}
```

- **Create** → szczegóły polityki → **Manage IAM Policy → Linked Access Keys → + Link** → wskaż swój klucz
- Nie trzeba restartować — działa od razu

**2. Bucket nie istnieje albo nazwa się różni**
- **Buckets** → sprawdź dokładną nazwę
- `mecze-archiwum` (myślnik) to **nie** to samo co `mecze_archiwum` (podkreślnik)
- Jeśli nazwa jest inna — popraw `S3_BUCKET` w `.env`

**3. Klucz jest za stary / został unieważniony**
- Utwórz nowy klucz z dostępem do bucketa

**Diagnostyka jednym poleceniem:**
```powershell
.\run.cmd --buckets --provider tigris
```
Pokaże endpoint, bucket z `.env`, listę bucketów widocznych dla klucza i wynik testu dostępu (`HeadBucket`).

---

## Co jest w chmurze po całej operacji

```
mecze-archiwum/
├── mecze/2023/01/2023-01.ndjson.gz
├── mecze/2023/02/2023-02.ndjson.gz
├── ...
└── _manifest.json      ← spis plików + sumy SHA-256 + liczba rekordów
```

Bucket jest **prywatny** — nikt bez klucza nie ma dostępu.

---

## Limity, o których warto pamiętać

| Limit (Tigris, plan darmowy) | Wartość | Twoje zużycie |
|---|---|---|
| Storage | 5 GB/mies. | 1 GB, po gzip ~200 MB ✅ |
| Zapisy (Class A) | 10 000/mies. | ~25 ✅ |
| Odczyty (Class B) | 100 000/mies. | ✅ |
| Egress | $0 bez limitu | ✅ |
| Karta | niewymagana | — |

> Gdybyś wgrywał każdy plik JSON **osobno**, 10 000 zapisów wyczerpałoby się w jednym przebiegu. Dlatego `--group month` pakuje miesiąc w jeden plik.
