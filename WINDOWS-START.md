# Windows: uruchomienie skryptu (PowerShell)

## Co poszło nie tak

```
PS C:\Users\Adria\BUKI> python scripts/pack-and-upload.py --init-env --provider tigris
nie znaleziono Python; uruchom bez argumentów, aby zainstalować
```

**Dwie rzeczy naraz:**

1. **Python nie jest zainstalowany.** W Windows `python` bez instalacji to atrapa („app execution alias"), która tylko otwiera Sklep Microsoft i wypisuje ten komunikat. To nie wina skryptu.
2. **W komendzie wkleiły się nawiasy i link** — `scripts/[pack-and-upload.py](http://pack-and-upload.py)`. To formatowanie z czatu, nie prawdziwa ścieżka. Prawdziwa to `scripts\pack-and-upload.py`.

---

## Krok 1: zainstaluj Python

**Opcja A — przez winget (najszybciej, w PowerShell):**
```powershell
winget install -e --id Python.Python.3.13
```

**Opcja B — instalator ze strony:**
1. Wejdź na https://www.python.org/downloads/windows/
2. Pobierz **Windows installer (64-bit)**
3. **W pierwszym oknie instalatora zaznacz „Add python.exe to PATH"** ← to najważniejsze
4. **Install Now**

**Krok 2: zamknij i otwórz PowerShell ponownie** (nowy PATH nie działa w starym oknie).

---

## Krok 2: sprawdź instalację

```powershell
py --version
```
Powinno wypisać np. `Python 3.13.7`.

> Na Windows używaj **`py`** zamiast `python` — to launcher, który zawsze znajdzie właściwą wersję, nawet gdy `python` nadal wskazuje na atrapę Sklepu.

Jeśli `py` też nie działa: **Ustawienia → Aplikacje → Zaawansowane ustawienia aplikacji → Aliasy wykonywania aplikacji** → **wyłącz** `python.exe` i `python3.exe`. Wtedy prawdziwy Python zacznie działać.

---

## Krok 3: zainstaluj biblioteki

```powershell
py -m pip install boto3 python-dotenv
```

---

## Krok 4: uruchom skrypt

Będąc w katalogu projektu (`C:\Users\Adria\BUKI`):

```powershell
cd C:\Users\Adria\BUKI
py scripts\pack-and-upload.py --init-env --provider tigris
```

### ⚠️ Jeśli dostajesz błąd „can't open file ... [pack-and-upload.py](http://...)"

To znaczy, że w komendę wkleiły się **nawiasy i link** z formatowania czatu. Prawdziwa nazwa pliku to `pack-and-upload.py` — bez `[ ]` i bez `(http://...)`.

**Nie pisz nazwy ręcznie — użyj TAB:** wpisz `py scripts\pack` i naciśnij **Tab**. PowerShell sam dokończy nazwę pliku.

Jeszcze prościej — użyj skrótu `run.cmd` (jest w projekcie):
```powershell
.\run.cmd --init-env --provider tigris
```
```powershell
.\run.cmd --check --provider tigris
```
```powershell
.\run.cmd --src dane --group month --gzip --provider tigris --upload --verify
```
`run.cmd` sam wywołuje `py` z właściwą ścieżką, więc działa z każdego katalogu.

**Sprawdź, czy plik w ogóle istnieje:**
```powershell
dir scripts
```
Powinieneś zobaczyć `pack-and-upload.py`. Jeśli nie ma — nie masz plików projektu w `C:\Users\Adria\BUKI` (patrz sekcja „Ściągnij projekt" na końcu).

Skrypt utworzy `C:\Users\Adria\BUKI\.env` i wypisze pełną ścieżkę.

---

## Krok 5: wpisz klucze

**Wariant A — skrypt zapyta o klucze (najbezpieczniejszy, bez Notatnika):**
```powershell
.\run.cmd --set-keys --provider tigris
```
Wklej `tid_...`, Enter, potem `tsec_...` (sekret **nie jest widoczny** na ekranie). Skrypt sam zapisze wartości do `.env`.

**Wariant B — Notatnik:**
```powershell
notepad .env
```

Uzupełnij dwie linie (reszta jest już gotowa):
```env
S3_KEY_ID=tid_twoj_nowy_klucz
S3_APP_KEY=tsec_twoj_nowy_sekret
```
Zapisz (Ctrl+S) i zamknij Notatnik.

> Jeśli zobaczysz `BLAD: brakuje zmiennych srodowiskowych: S3_KEY_ID, S3_APP_KEY` — to znaczy, że `.env` istnieje, ale te dwie linie są nadal puste. Wróć do tego kroku.

> ⚠️ Notatnik może zapisać jako `.env.txt` — wybierz „Wszystkie pliki" w polu typu, albo sprawdź: `dir .env*`

---

## Krok 6: test połączenia

```powershell
py scripts\pack-and-upload.py --check --provider tigris
```

Oczekiwane:
```
Konfiguracja:
  plik .env:   C:\Users\Adria\BUKI\.env
  S3_KEY_ID    tid_...56
  S3_BUCKET    mecze-archiwum
  endpoint:    https://t3.storage.dev
  region:      auto

Test polaczenia (listowanie obiektow)...
  ✅ OK — polaczenie i uprawnienia dzialaja.
```

---

## Krok 7: wgraj dane

Załóżmy, że pliki JSON masz w `C:\Users\Adria\BUKI\dane`:

```powershell
# podglad — nic nie wysyla
py scripts\pack-and-upload.py --src dane --group month --gzip --provider tigris --dry-run

# wysylka + weryfikacja
py scripts\pack-and-upload.py --src dane --group month --gzip --provider tigris --upload --verify
```

---

## Rozwiązywanie problemów

| Komunikat | Przyczyna | Rozwiązanie |
|---|---|---|
| `nie znaleziono Python; uruchom bez argumentów...` | brak Pythona (atrapa Sklepu) | krok 1, potem **nowe** okno PowerShell |
| `python : nie można rozpoznać nazwy...` | brak PATH | użyj `py`; przeinstaluj z „Add to PATH" |
| `ModuleNotFoundError: No module named 'boto3'` | brak bibliotek | `py -m pip install boto3 python-dotenv` |
| `plik .env: NIE ZNALEZIONY` | uruchamiasz z innego folderu | `cd` do katalogu projektu, sprawdź `dir .env` |
| `AccessDenied` | klucz bez dostępu do bucketa | konsola Tigris → Access Keys → nadaj dostęp do `mecze-archiwum` |
| `SignatureDoesNotMatch` | zły sekret **albo** region ≠ `auto` | sprawdź `S3_REGION=auto` i wklej sekret ponownie |
| `SSLError` / `ConnectionError` | firewall, VPN, antywirus | wyłącz VPN; dodaj wyjątek dla `python.exe`; sprawdź firmową sieć |
| `can't open file '...[pack-and-upload.py](http://...)'` | wklejone nawiasy i link z czatu | `py scripts\pack` + **Tab**, albo `.\run.cmd --init-env --provider tigris` |
| `SyntaxError` przy uruchomieniu | wklejone `[ ]` lub `( )` z czatu | użyj `run.cmd` albo TAB |
| Notatnik zapisał `.env.txt` | domyślne rozszerzenie | `Rename-Item .env.txt .env` |

---

## Alternatywa: bez Pythona, przez rclone

Jeśli nie chcesz instalować Pythona, **rclone** to jeden plik `.exe`, bez instalatora.

1. Pobierz **Windows (64-bit)** z https://rclone.org/downloads/ i rozpakuj np. do `C:\Users\Adria\rclone\`
2. W PowerShell:
```powershell
cd C:\Users\Adria\rclone
.\rclone.exe config
```
3. Odpowiadaj:
```
n            (new remote)
name>        tigris
Storage>     5        (Amazon S3 Compatible Storage) — numer wybierz z listy
provider>    Other
env_auth>    false
access_key_id>      tid_twoj_klucz
secret_access_key>  tsec_twoj_sekret
region>      auto
endpoint>    https://t3.storage.dev
acl>         private
```
4. Wyślij dane:
```powershell
.\rclone.exe copy C:\Users\Adria\BUKI\dane tigris:mecze-archiwum/mecze --progress --transfers 8
```
5. Sprawdź, co jest w chmurze:
```powershell
.\rclone.exe ls tigris:mecze-archiwum/mecze
```

> rclone **nie pakuje** plików w miesięczne paczki — wysyła je 1:1. To ważne: Tigris ma limit **10 000 zapisów miesięcznie**. Jeśli masz tysiące małych plików JSON, lepiej użyć skryptu Python (on pakuje miesiąc w jeden plik).

---

## Ściągnij projekt na swój komputer

Pliki, które widzisz w podglądzie Areny, **nie są automatycznie na Twoim dysku**. Jeśli `dir run.cmd` nic nie znajduje, pobierz projekt — repo jest **publiczne**.

### Opcja A: jedna komenda (PowerShell)

Wklej cały blok naraz:

```powershell
cd C:\Users\Adria\BUKI
Invoke-WebRequest -UseBasicParsing -Uri https://github.com/adistgai/001/archive/refs/heads/arena/932ae369-001.zip -OutFile repo.zip
Expand-Archive repo.zip -DestinationPath . -Force
cd 001-arena-932ae369-001
dir run.cmd
```

Ostatnia linia musi pokazać plik `run.cmd`. Jeśli tak — jesteś w dobrym katalogu.

### Opcja B: przez przeglądarkę (bez terminala)

1. Wejdź na **https://github.com/adistgai/001/archive/refs/heads/arena/932ae369-001.zip**
2. Zapisz plik
3. Kliknij prawym → **Wyodrębnij wszystko** → do `C:\Users\Adria\BUKI`
4. Wejdź do powstałego folderu `001-arena-932ae369-001`
5. W pasku adresu Eksploratora wpisz `powershell` i naciśnij Enter — otworzy się PowerShell **w tym folderze**

### Opcja C: masz Gita?

```powershell
cd C:\Users\Adria
git clone -b arena/932ae369-001 https://github.com/adistgai/001.git BUKI-projekt
cd BUKI-projekt
```

### Struktura po pobraniu

```
001-arena-932ae369-001\
├── run.cmd              ← skrót do uruchamiania
├── .env.example         ← wzór konfiguracji
├── WINDOWS-START.md     ← ta instrukcja
├── PROJEKT-MECZE-1GB.md
└── scripts\
    └── pack-and-upload.py
```

> Folder musi powstać **raz** — potem wszystkie komendy uruchamiasz już z jego wnętrza. Jeśli zamkniesz PowerShell, wróć przez `cd C:\Users\Adria\BUKI\001-arena-932ae369-001`.
