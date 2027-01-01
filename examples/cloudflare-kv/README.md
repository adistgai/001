# Cloudflare KV jako magazyn JSON — BEZ karty

Gotowy Worker z REST API do plików JSON. **Nie wymaga podawania karty** — działa na planie Workers Free.

**Przetestowane lokalnie (wrangler 4.177.0):** zapis, odczyt, lista, 404, usuwanie — wszystko OK.

## API

| Metoda | Ścieżka | Opis |
|---|---|---|
| `PUT` | `/json/<klucz>` | zapisz JSON (body = dowolny JSON) |
| `GET` | `/json/<klucz>` | odczytaj JSON |
| `DELETE` | `/json/<klucz>` | usuń |
| `GET` | `/json?prefix=users/` | lista kluczy |
| `GET` | `/health` | status + czy włączone uwierzytelnianie |

Klucz to odpowiednik nazwy pliku — `users/123` zamiast `users/123.json`. Ukośniki są dozwolone.

## Wdrożenie krok po kroku (ok. 5 minut)

**1. Zaloguj się na swoje konto Cloudflare** (otworzy przeglądarkę z logowaniem — to Twoje konto, nic nie musisz mi podawać):
```bash
cd examples/cloudflare-kv
npx wrangler login
```

**2. Sprawdź, że widzi Twoje konto:**
```bash
npx wrangler whoami
```
Powinno pokazać Twój e-mail i account ID `309311bb67710b869f8e964c596f6931`.

**3. Utwórz namespace KV i skopiuj `id` do `wrangler.toml`:**
```bash
npx wrangler kv namespace create JSON_STORE
```
Wyjście np.:
```
[[kv_namespaces]]
binding = "JSON_STORE"
id = "abc123def456..."   <-- wklej to do wrangler.toml
```

**4. Ustaw sekret (WAŻNE — bez tego każdy może czytać i pisać Twoje JSON-y):**
```bash
npx wrangler secret put AUTH_TOKEN
# wpisz dowolny długi losowy ciąg, np. wynik: openssl rand -hex 32
```

**5. Deploy:**
```bash
npx wrangler deploy
```
Dostaniesz adres typu `https://json-kv-worker.<twoj-subdomain>.workers.dev`.

**6. Test na produkcji:**
```bash
export WORKER=https://json-kv-worker.TWOJ-SUBDOMAIN.workers.dev
export TOKEN=twoj-token-z-kroku-4

curl -X PUT $WORKER/json/users/123 \
  -H "Authorization: Bearer $TOKEN" \
  -d '{"id":123,"imie":"Jan"}'

curl $WORKER/json/users/123 -H "Authorization: Bearer $TOKEN"
```

## Co dostajesz i ile to kosztuje

| Limit (Workers Free) | Wartość |
|---|---|
| Przechowywanie KV | 1 GB |
| Odczyty | 100 000 / dzień |
| Zapisy, usunięcia, listy | 1 000 / dzień |
| Requesty Workera | 100 000 / dzień |
| Karta | **niewymagana** |

⚠️ Limit **1 000 zapisów dziennie** to jedyne realne wąskie gardło. Do konfiguracji, ustawień, cache i danych zmienianych kilka razy dziennie — w zupełności wystarczy.

Sprawdź zużycie: pytanie `npx wrangler tail` (logi na żywo) albo panel → Workers & Pages → KV.

## Różnice względem R2

| | Cloudflare KV | Cloudflare R2 |
|---|---|---|
| Karta | ❌ nie | ✅ tak |
| Model | klucz → wartość JSON (max 25 MB/wartość) | plik-obiekt (max 5 TB) |
| Limit darmowy | 1 GB, 100k odczytów/dzień | 10 GB, bez limitu egressu |
| Lista kluczy | `list()` z prefiksem | `ListObjectsV2` |
| Kiedy wybrać | konfig, ustawienia, małe JSON-y | duże pliki, backup, produkcja |

## Pliki

- `worker-kv.js` — cały Worker (jeden plik, zero zależności)
- `wrangler.toml` — konfiguracja bindingu KV
- `package.json` — skrypty `npm run deploy`, `npm run dev`, `npm run dry-run`

## Linki

- KV — dokumentacja: https://developers.cloudflare.com/kv/
- KV — limity i ceny: https://developers.cloudflare.com/kv/platform/pricing/
- Workers — limity planu Free: https://developers.cloudflare.com/workers/platform/limits/
- Wrangler — komendy: https://developers.cloudflare.com/workers/wrangler/commands/
