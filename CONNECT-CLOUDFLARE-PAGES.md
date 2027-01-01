# Czy da się połączyć Arena AI z Cloudflare Pages?

**Krótko: nie ma bezpośredniego konektora** — sprawdziłem, Arena nie oferuje integracji z Cloudflare (zwraca „unsupported"). Ale efekt „Arena publikuje na Cloudflare Pages" osiągasz **trzema drogami** — i wszystkie są w tym repo.

> ⚠️ **Nigdy nie wklejaj tokenu API Cloudflare do czatu.** Nie jest mi potrzebny. Token trzymaj w GitHub Secrets albo lokalnie w `.env` / zmiennej środowiskowej.

---

## Droga 1: GitHub Actions → Pages ⭐ ZALECANE

Raz ustawiasz, potem **każdy push = automatyczny deploy**. Ja pracuję w repo, Ty nie robisz nic ręcznie.

**Jak to spiąć (jednorazowo, ~3 minuty):**

1. **Utwórz token API Cloudflare**
   - https://dash.cloudflare.com/profile/api-tokens → **Create Token** → **Custom token**
   - Permissions: **Account → Cloudflare Pages → Edit**
   - Account Resources: Twoje konto
   - **Create Token** → skopiuj (pokazuje się tylko raz)

2. **Wrzuć token do GitHub Secrets** (nie do czatu!)
   - Twoje repo na GitHubie → **Settings → Secrets and variables → Actions → New repository secret**
   - `CLOUDFLARE_API_TOKEN` = wklej token z kroku 1
   - `CLOUDFLARE_ACCOUNT_ID` = `309311bb67710b869f8e964c596f6931`

3. **Push na `main`** — workflow `.github/workflows/deploy-cloudflare-pages.yml` sam zbuduje i opublikuje `site/` jako projekt `moja-strona`.

**Co się dzieje dalej:** każda zmiana w `site/` (którą zrobię ja albo Ty) trafia na produkcję po pushu. Adres: `https://moja-strona.pages.dev`. Własną domenę podłączasz w panelu Pages → Custom domains.

**Sprawdzenie:** GitHub → zakładka **Actions** → „Deploy to Cloudflare Pages" → zielony check = opublikowane.

---

## Droga 2: Jedna komenda u Ciebie (bez GitHuba)

Jeśli nie chcesz GitHuba — deploy jednym poleceniem z katalogu repo:

```bash
npx wrangler login          # logujesz się na swoje konto w przeglądarce
npx wrangler pages deploy site --project-name=moja-strona
```

Przy pierwszym uruchomieniu Wrangler utworzy projekt Pages i poda adres `*.pages.dev`. Kolejne deploye to ta sama komenda (albo `npx wrangler pages deploy site` — zapamięta projekt).

Alternatywnie: panel → **Workers & Pages → Create → Pages → Upload assets** → przeciągnij folder `site/`.

---

## Droga 3: Vercel (masz już włączony konektor)

Konektor **Vercel jest aktywny** w tej rozmowie, więc to jedyna platforma hostingowa, z którą mogę współpracować bezpośrednio. Jeśli celem jest po prostu „darmowa strona", Vercel Hobby wystarczy.

| | Cloudflare Pages | Vercel Hobby |
|---|---|---|
| Transfer | nielimitowany | 100 GB/mies. |
| Buildy | 500/mies. | 100 deployów/dzień |
| Karta | nie | nie |
| Komercyjne użycie | ✅ dozwolone | ❌ **tylko niekomercyjne** |
| Domeny | 100/projekt | własna domena |

⚠️ Vercel Hobby jest **tylko do użytku niekomercyjnego** — strona firmowa ze sklepem czy reklamami wymaga Pro ($20/mies.). Cloudflare Pages nie ma tego ograniczenia, dlatego dla strony „na serio" lepszy jest Pages.

---

## Co już jest gotowe w repo

```
site/
├── index.html   ← strona główna (podmień na swoją treść)
├── 404.html     ← własna strona błędu
└── _headers     ← nagłówki bezpieczeństwa + cache
.github/workflows/
└── deploy-cloudflare-pages.yml  ← automatyczny deploy po pushu
```

## Limity Pages (plan Free) — przypomnienie

| Limit | Wartość |
|---|---|
| Requesty i bandwidth plików statycznych | **bez limitu** |
| Buildy | 500 / miesiąc |
| Pliki na stronę | 20 000 |
| Max rozmiar pliku | 25 MiB |
| Własne domeny | 100 / projekt |
| HTTPS | darmowe |
| Karta | **niewymagana** |

## Linki

- Tokeny API: https://dash.cloudflare.com/profile/api-tokens
- Pages — dokumentacja: https://developers.cloudflare.com/pages/
- Pages — limity: https://developers.cloudflare.com/pages/platform/limits/
- Pages — deploy przez CI: https://developers.cloudflare.com/pages/how-to/use-direct-upload-with-continuous-integration/
- wrangler-action (GitHub Action): https://github.com/cloudflare/wrangler-action
