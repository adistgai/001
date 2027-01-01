# Archiwum ~500 MB — dlaczego 2 repozytoria nie pomogą i co zrobić zamiast

## Krótka odpowiedź

**500 MB w jednym repo jest już w normie** — GitHub zaleca trzymać repo **poniżej 1 GB**, a „mocno zaleca" poniżej 5 GB (limit on-disk: 10 GB) [1](https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits). Czyli dzielenie na 2 × 250 MB **nie ratuje Cię przed niczym** — rozwiązuje problem, którego nie masz.

Prawdziwy problem jest inny: **Git blokuje pliki powyżej 100 MiB** [2](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github). Twoje 500 MB i tak musiałoby być pocięte na **minimum 6 kawałków** — niezależnie od liczby repozytoriów.

## Cztery fakty, które przekreślają ten pomysł

| Limit GitHuba | Wartość | Co to znaczy dla Ciebie |
|---|---|---|
| Plik w repo (twardy blok) | **100 MiB** | 500 MB nie wejdzie jako 1 plik — push odrzucony |
| Ostrzeżenie | 50 MiB | dostajesz warning już przy 50 MB |
| Jeden push | 2 GB | ok, ale plik i tak max 100 MiB |
| Rozmiar repo (zalecane) | < 1 GB | **500 MB mieści się w jednym repo** |
| Upload przez przeglądarkę | 25 MiB | przez www nie wgrasz nawet kawałka |
| Git LFS (Free) | 10 GiB storage + **10 GiB transferu/mies.** | 500 MB × 20 klonów = limit wyczerpany |

Dodatkowo:

1. **Historia rośnie w nieskończoność.** Archiwum ZIP/7z jest już skompresowane, więc Git nie potrafi go sensownie odchudzić. Każda nowa wersja archiwum = kolejne 500 MB w historii. Po 3 aktualizacjach repo ma **2 GB**, choć „plików jest 500 MB".
2. **Każdy klon to 500 MB.** Każdy, kto sklonuje repo, czeka i pobiera całe archiwum — nawet jeśli chce tylko 2 kB kodu.
3. **Nie da się tego łatwo usunąć.** Usunięcie pliku nie usuwa go z historii — trzeba `git filter-repo` i force-push.
4. **GitHub sam pisze: „Git nie jest zaprojektowany jako narzędzie do backupu"** [2](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github).

Dzielenie na 2 repozytoria dokłada tylko: 2× konfigurację, 2× CI, 2× linki i zero realnych korzyści.

---

## Rozwiązanie: 1 repo + GitHub Releases ⭐

**Release** to osobny magazyn plików-binariów, **poza historią Gita**. Idealne do archiwum.

| | Wartość |
|---|---|
| Max rozmiar 1 pliku w release | **2 GiB** (500 MB wchodzi bez problemu, bez cięcia) |
| Limit łącznego rozmiaru release | **brak** |
| Limit transferu / bandwidth | **brak** [3](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases) |
| Wpływ na `git clone` | **żaden** — archiwum nie trafia do repo |
| Koszt | **0 zł** |
| Karta | **niewymagana** |
| Serwowanie | CDN GitHuba, obsługuje HTTP Range |

**Adres pliku jest stały i publiczny:**
```
https://github.com/TWOJ-USER/TWOJE-REPO/releases/download/archiwum-v1/archiwum-2026.zip
```

### Jak to zrobić (3 komendy)

```bash
# 1. Spakuj archiwum (przykład: katalog "dane/")
tar -czf archiwum-2026.tar.gz dane/

# 2. Utwórz release i wgraj plik
gh release create archiwum-v1 archiwum-2026.tar.gz \
  --title "Archiwum 2026" --notes "Backup z 2026-01-01"

# 3. Sprawdź
gh release view archiwum-v1
```

Albo przez panel: repo → **Releases → Draft a new release** → tag `archiwum-v1` → przeciągnij plik → **Publish release**.

Gotowy skrypt z sumą kontrolną: [`scripts/publish-archive.sh`](scripts/publish-archive.sh)

> ⚠️ **Archiwum nie może iść do Gita.** Dodaj katalog do `.gitignore` (już zrobione: `archiwum/`). Jeśli przez pomyłkę zacommitujesz duży plik — usuń go z historii przez `git filter-repo`, nie zwykłym `git rm`.
>
> ⚠️ **Prywatne dane?** Assety w publicznym repo są **publiczne**. Dla danych prywatnych release GitHuba **nie jest** dobrym miejscem — weź Backblaze B2 (10 GB, bez karty) i prywatny bucket.

---

## Jeśli chcesz więcej niż GitHub daje

| Opcja | Darmowo | Karta | Kiedy |
|---|---|---|---|
| **GitHub Releases** | 2 GiB/plik, bez limitu transferu | ❌ nie | ⭐ domyślny wybór, 500 MB |
| **Backblaze B2** | 10 GB, egress do 3× pojemności | ❌ nie | dane prywatne, dużo pobrań |
| **Tigris** | 5 GB, egress $0 | ❌ nie | zamiennik R2 przez S3 API |
| **Cloudflare R2** | 10 GB, egress $0 | ✅ tak | jeśli już masz kartę |
| Git LFS | 10 GiB storage + transferu/mies. | ❌ nie | gdy plik musi być w repo |
| Repo × 2 po 250 MB | ~2 GB | ❌ nie | ❌ **nie rób tego** — patrz wyżej |

**Moja rekomendacja:** archiwum 500 MB → **GitHub Release w jednym repo**. Zero kosztów, zero karty, zero wpływu na klonowanie, link działający na stałe.

Jeśli dane są **prywatne** → **Backblaze B2** (10 GB, bez karty): wgrywasz przez `rclone` albo S3 SDK, generujesz prywatny link z ważnością.

---

## Linki

- Limity repozytorium: https://docs.github.com/en/repositories/creating-and-managing-repositories/repository-limits
- Duże pliki: https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github
- Releases: https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases
- `gh release create`: https://cli.github.com/manual/gh_release_create
- Usuwanie z historii (`git filter-repo`): https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository
