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

## KROK 6 — Wrzuć swoje pliki JSON do folderu `dane`

```powershell
mkdir dane
dir dane
```

Skopiuj tam swoje pliki JSON (przeciągnij w Eksploratorze albo `Copy-Item`). Mogą być w podfolderach — skrypt czyta rekurencyjnie.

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
| `AccessDenied` | krok 2 — klucz nie ma przypisanego bucketa `mecze-archiwum` |
| `SignatureDoesNotMatch` | zły sekret **albo** `S3_REGION` nie jest `auto` |
| `InvalidAccessKeyId` | klucz usunięty albo ID i sekret zamienione miejscami |
| `NoSuchBucket` | literówka w `S3_BUCKET` — musi być `mecze-archiwum` |
| `SSLError` / `ConnectionError` | VPN, firewall, antywirus — wyłącz VPN i spróbuj |
| `.env.txt` zamiast `.env` | `Rename-Item .env.txt .env` |
| `can't open file '...[pack-and-upload.py](http://...)'` | wkleiły się nawiasy z czatu — wpisz `run.cmd` sam |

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
