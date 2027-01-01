# Cloudflare R2 = magazyn plików JSON — instrukcja krok po kroku

> 🚫 **Nie chcesz podawać karty?** R2 tego wymaga. Zobacz **[ALTERNATYWY-BEZ-KARTY.md](ALTERNATYWY-BEZ-KARTY.md)** — 5 zamienników bez karty (GitHub, Cloudflare KV, Supabase, Vercel Blob, Tigris/B2) z gotowymi przykładami kodu.

> **R2 to nie baza danych.** To magazyn obiektów (jak S3). Każdy plik JSON to jeden obiekt.
> Zapisujesz `users/123.json`, odczytujesz go po kluczu (nazwie). Idealne do: konfiguracji, backupów, danych statycznych, cache, plików generowanych przez aplikację.

**Darmowy limit co miesiąc (Standard):** 10 GB przechowywania + 1 mln zapisów (Class A) + 10 mln odczytów (Class B) + **egress (pobieranie z internetu) = 0 zł / za darmo, bez limitu**.
Powyżej: $0.015/GB-mies. (od 1.01.2027 dla nowych subskrypcji $0.0185), Class A $4.50/mln, Class B $0.36/mln.

Oficjalne linki znajdziesz na dole w sekcji [Linki](#linki-oficjalne).

---

## Spis treści

1. [Co musisz mieć](#1-co-musisz-mieć)
2. [Krok 1: Załóż konto Cloudflare](#2-krok-1-założ-konto-cloudflare)
3. [Krok 2: Włącz R2](#3-krok-2-włącz-r2)
4. [Krok 3: Utwórz bucket](#4-krok-3-utwórz-bucket)
5. [Krok 4: Utwórz klucze API (S3)](#5-krok-4-utwórz-klucze-api-s3)
6. [Krok 5: Zapisz 4 wartości](#6-krok-5-zapisz-4-wartości)
7. [Krok 6: Zainstaluj SDK](#7-krok-6-zainstaluj-sdk)
8. [Krok 7: Zapisz / odczytaj / listuj / usuń JSON](#8-krok-7-zapisz--odczytaj--listuj--usuń-json)
9. [Krok 8: Publiczny dostęp do JSON (3 warianty)](#9-krok-8-publiczny-dostęp-do-json-3-warianty)
10. [Krok 9: CORS (jeśli frontend ma pobierać JSON z przeglądarki)](#10-krok-9-cors-jeśli-frontend-ma-pobierać-json-z-przeglądarki)
11. [Krok 10: Test szybki (curl / AWS CLI)](#11-krok-10-test-szybki-curl--aws-cli)
12. [Wariant B: Cloudflare Worker + binding R2 (bez kluczy S3)](#12-wariant-b-cloudflare-worker--binding-r2-bez-kluczy-s3)
13. [Najczęstsze błędy](#13-najczęstsze-błędy)
14. [Limity i ceny](#14-limity-i-ceny)
15. [Linki oficjalne](#linki-oficjalne)
16. [Gotowe przykłady w tym repo](#gotowe-przykłady-w-tym-repo)

---

## 1. Co musisz mieć

- Konto Cloudflare (darmowe wystarczy)
- Karta płatnicza do aktywacji R2 — **Cloudflare wymaga dodania karty, nawet dla darmowego planu** (nie jest pobierana opłata, dopóki nie przekroczysz darmowych limitów). To wymóg Cloudflare, nie da się tego obejść.
- Opcjonalnie: własna domena w Cloudflare (tylko jeśli chcesz publiczny URL typu `https://files.twojadomena.pl/users/123.json`)

---

## 2. Krok 1: Załóż konto Cloudflare

1. Wejdź na: **https://dash.cloudflare.com/sign-up**
2. Podaj e-mail + hasło → **Sign Up**
3. Potwierdź e-mail z linku aktywacyjnego
4. Zaloguj się do panelu: **https://dash.cloudflare.com/**

> Jeśli masz już konto — pomiń ten krok.

---

## 3. Krok 2: Włącz R2

1. W panelu Cloudflare kliknij w lewym menu: **R2 Object Storage** (lub **Storage & Databases → R2**)
2. Kliknij **Overview**
3. Jeśli widzisz przycisk **Enable R2 / Add payment method** — kliknij go
4. Dodaj kartę (wymagane przez Cloudflare). Wybierz plan **Pay as you go** (domyślny, płacisz tylko za nadwyżkę ponad darmowy limit)
5. Potwierdź — R2 jest teraz aktywne

Link bezpośredni: **https://dash.cloudflare.com/?to=/:account/r2/overview**

---

## 4. Krok 3: Utwórz bucket

Bucket = folder główny. Np. `moje-jsony`.

**Wariant A — przez panel (najprostszy):**

1. **R2 → Overview → Create bucket**
2. **Bucket name:** np. `moje-jsony` (małe litery, myślniki, min. 3 znaki)
3. **Location:** zostaw **Automatic** (domyślnie najbliższy region) — dla Europy możesz wybrać `Western Europe (weur)` lub `Eastern Europe (eeur)`. To tylko podpowiedź lokalizacji, nie gwarancja.
4. **Storage class:** **Standard** (dla JSON-ów używanych często — ma darmowy limit)
5. Kliknij **Create bucket**

**Wariant B — przez Wrangler CLI:**

```bash
npx wrangler login
npx wrangler r2 bucket create moje-jsony
npx wrangler r2 bucket list
```

> Nowy bucket jest **domyślnie prywatny**. Nikt z zewnątrz nie ma do niego dostępu, dopóki sam go nie włączysz (Krok 8).

---

## 5. Krok 4: Utwórz klucze API (S3)

R2 działa jak Amazon S3 — potrzebujesz kluczy S3, żeby pisać/odczytywać pliki z kodu (Node, Python, PHP itd.).

1. **R2 → Overview** (strona główna R2)
2. Po prawej stronie znajdź sekcję **API Tokens** → kliknij **Manage R2 API Tokens**
3. Kliknij **Create Account API Token** (lub **Create User API token**)
4. Ustaw:
   - **Token name:** np. `json-storage-app`
   - **Permissions:** **Object Read & Write**
   - **Apply to specific buckets only:** wybierz `moje-jsony` (zalecane — najmniejsze uprawnienia)
   - **TTL:** zostaw domyślne / `No expiration`
5. Kliknij **Create API Token**
6. Na ekranie potwierdzenia zobaczysz:
   - **Access Key ID**
   - **Secret Access Key** ← ⚠️ **skopiuj od razu, nie zobaczysz go drugi raz!**
   - **S3 API endpoint** na dole strony, np. `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`

---

## 6. Krok 5: Zapisz 4 wartości

Te 4 wartości to cała konfiguracja. Zapisz je w `.env` (nigdy nie commituj `.env` do Gita!):

```env
R2_ACCOUNT_ID=twoj_account_id
R2_ACCESS_KEY_ID=twoj_access_key_id
R2_SECRET_ACCESS_KEY=twoj_secret_access_key
R2_BUCKET=moje-jsony
R2_ENDPOINT=https://twoj_account_id.r2.cloudflarestorage.com
```

Gdzie znaleźć **Account ID**?
- W URL-u panelu: `https://dash.cloudflare.com/<ACCOUNT_ID>/r2` — to jest Twój Account ID
- Albo na stronie głównej R2, pod nazwą konta

Gotowy szablon: [`/.env.example`](.env.example)

---

## 7. Krok 6: Zainstaluj SDK

### Node.js (JavaScript / TypeScript)

```bash
npm init -y
npm install @aws-sdk/client-s3 dotenv
```

### Python

```bash
pip install boto3 python-dotenv
```

### AWS CLI (opcjonalnie, do testów)

```bash
# macOS
brew install awscli
# Windows / Linux: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html
```

---

## 8. Krok 7: Zapisz / odczytaj / listuj / usuń JSON

### Node.js — pełny przykład

```js
import { S3Client, PutObjectCommand, GetObjectCommand, ListObjectsV2Command, DeleteObjectCommand } from "@aws-sdk/client-s3";
import "dotenv/config";

const s3 = new S3Client({
  region: "auto", // wymagane przez SDK, R2 ignoruje wartość
  endpoint: process.env.R2_ENDPOINT, // https://<ACCOUNT_ID>.r2.cloudflarestorage.com
  credentials: {
    accessKeyId: process.env.R2_ACCESS_KEY_ID,
    secretAccessKey: process.env.R2_SECRET_ACCESS_KEY,
  },
});

const BUCKET = process.env.R2_BUCKET;

// 1) ZAPISZ JSON
const dane = { id: 123, imie: "Jan", rola: "admin", data: new Date().toISOString() };

await s3.send(new PutObjectCommand({
  Bucket: BUCKET,
  Key: "users/123.json",              // ścieżka w buckecie
  Body: JSON.stringify(dane, null, 2),
  ContentType: "application/json",   // ważne dla JSON!
}));

// 2) ODCZYTAJ JSON
const res = await s3.send(new GetObjectCommand({ Bucket: BUCKET, Key: "users/123.json" }));
const tekst = await res.Body.transformToString();
const odczytane = JSON.parse(tekst);
console.log(odczytane);

// 3) LISTUJ wszystkie JSON-y
const lista = await s3.send(new ListObjectsV2Command({ Bucket: BUCKET, Prefix: "users/" }));
console.log(lista.Contents?.map(o => o.Key));

// 4) USUŃ JSON
await s3.send(new DeleteObjectCommand({ Bucket: BUCKET, Key: "users/123.json" }));
```

Gotowy, uruchamialny plik: [`examples/node/json-r2.js`](examples/node/json-r2.js)

Uruchomienie:
```bash
cd examples/node
npm install
cp ../../.env.example .env   # uzupełnij swoimi wartościami
node json-r2.js
```

### Python — pełny przykład

```python
import boto3, json, os
from dotenv import load_dotenv
load_dotenv()

s3 = boto3.client(
    "s3",
    endpoint_url=os.environ["R2_ENDPOINT"],
    aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
    region_name="auto",
)

BUCKET = os.environ["R2_BUCKET"]

# 1) ZAPISZ
dane = {"id": 123, "imie": "Jan", "rola": "admin"}
s3.put_object(Bucket=BUCKET, Key="users/123.json",
              Body=json.dumps(dane, indent=2),
              ContentType="application/json")

# 2) ODCZYTAJ
obj = s3.get_object(Bucket=BUCKET, Key="users/123.json")
odczytane = json.loads(obj["Body"].read())
print(odczytane)

# 3) LISTUJ
for o in s3.list_objects_v2(Bucket=BUCKET, Prefix="users/").get("Contents", []):
    print(o["Key"])

# 4) USUŃ
s3.delete_object(Bucket=BUCKET, Key="users/123.json")
```

Gotowy plik: [`examples/python/json-r2.py`](examples/python/json-r2.py)

> **Zasada kluczy (Key):** traktuj bucket jak system plików. `users/123.json`, `config/app.json`, `backups/2026-01-01.json` — to po prostu nazwy obiektów. Nie ma prawdziwych folderów, ale prefix `users/` działa jak folder przy listowaniu.

---

## 9. Krok 8: Publiczny dostęp do JSON (3 warianty)

Wybierz **jeden** wariant zależnie od potrzeb:

### Wariant 1: Publiczny bucket przez `r2.dev` (tylko do testów!)

Daje URL typu `https://pub-xxxx.r2.dev/users/123.json`. Limitowany (setki req/s), bez cache/WAF. **Nie do produkcji.**

1. **R2 → wybierz bucket → Settings**
2. Sekcja **Public Development URL** → **Enable**
3. Wpisz `allow` → **Allow**
4. Skopiuj URL `https://pub-....r2.dev` — Twój JSON jest teraz pod adresem `https://pub-....r2.dev/users/123.json`

### Wariant 2: Publiczny bucket przez własną domenę (PRODUKCJA ✅)

Daje URL typu `https://files.twojadomena.pl/users/123.json` + cache Cloudflare.

**Wymagania:** domena musi być dodana do tego samego konta Cloudflare (strefa DNS w Cloudflare).

1. **R2 → wybierz bucket → Settings**
2. Sekcja **Custom Domains** → **Add**
3. Wpisz np. `files.twojadomena.pl` → **Continue**
4. Kliknij **Connect Domain** — Cloudflare sam doda rekord CNAME
5. Poczekaj kilka minut, aż status zmieni się z `Initializing` na `Active`
6. Gotowe: `https://files.twojadomena.pl/users/123.json`

> Bucket nadal **nie pozwala na listowanie** zawartości pod adresem głównym — trzeba znać dokładną ścieżkę pliku. To normalne i bezpieczne.

### Wariant 3: Prywatny bucket + Presigned URL (najbezpieczniejszy dla wrażliwych JSON-ów)

Bucket zostaje prywatny. Serwer generuje tymczasowy link (np. ważny 1 godzinę), który działa bez kluczy.

**Node.js:**
```js
import { S3Client, GetObjectCommand } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";

const url = await getSignedUrl(s3, new GetObjectCommand({ Bucket: BUCKET, Key: "users/123.json" }), { expiresIn: 3600 });
console.log(url); // link ważny 1h
```

**Python:**
```python
url = s3.generate_presigned_url("get_object",
    Params={"Bucket": BUCKET, "Key": "users/123.json"}, ExpiresIn=3600)
print(url)
```

Ważne: presigned URL działa **tylko** na endpoincie S3 (`<ACCOUNT_ID>.r2.cloudflarestorage.com`), nie na custom domain. Ważność: od 1 sekundy do 7 dni.

---

## 10. Krok 9: CORS (jeśli frontend ma pobierać JSON z przeglądarki)

Jeśli Twoja strona (np. `https://twoja-apka.pl`) ma robić `fetch("https://files.twojadomena.pl/users/123.json")`, musisz ustawić CORS na buckecie — inaczej przeglądarka zablokuje żądanie.

1. **R2 → wybierz bucket → Settings → CORS Policy → Edit**
2. Wklej:

```json
[
  {
    "AllowedOrigins": ["https://twoja-apka.pl"],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

3. **Save**
4. Poczekaj do ~30 sekund na propagację

> CORS to **polityka przeglądarki, nie zabezpieczenie**. Publiczny JSON i tak jest publiczny dla każdego, kto zna URL — CORS tylko pozwala Twojej stronie go pobrać.

---

## 11. Krok 10: Test szybki (curl / AWS CLI)

**Test przez curl (po włączeniu publicznego dostępu):**
```bash
curl -s https://files.twojadomena.pl/users/123.json
curl -sI https://files.twojadomena.pl/users/123.json | head -1   # oczekiwane: HTTP/2 200
```

**Test przez AWS CLI:**
```bash
export AWS_ACCESS_KEY_ID=twoj_access_key_id
export AWS_SECRET_ACCESS_KEY=twoj_secret_access_key
export AWS_DEFAULT_REGION=auto

aws s3 ls s3://moje-jsony/ --endpoint-url https://<ACCOUNT_ID>.r2.cloudflarestorage.com
echo '{"test":1}' > test.json
aws s3 cp test.json s3://moje-jsony/test.json --endpoint-url https://<ACCOUNT_ID>.r2.cloudflarestorage.com
aws s3 cp s3://moje-jsony/test.json - --endpoint-url https://<ACCOUNT_ID>.r2.cloudflarestorage.com
```

---

## 12. Wariant B: Cloudflare Worker + binding R2 (bez kluczy S3)

Jeśli Twoja aplikacja działa na Cloudflare Workers, **nie potrzebujesz kluczy S3 w ogóle** — Worker dostaje bezpośredni dostęp do bucketa przez binding.

`wrangler.toml`:
```toml
[[r2_buckets]]
binding = "JSON_BUCKET"
bucket_name = "moje-jsony"
```

`worker.js`:
```js
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const key = url.pathname.slice(1); // np. "users/123.json"

    if (request.method === "PUT") {
      const body = await request.json();
      await env.JSON_BUCKET.put(key, JSON.stringify(body), {
        httpMetadata: { contentType: "application/json" },
      });
      return Response.json({ ok: true });
    }

    const obj = await env.JSON_BUCKET.get(key);
    if (!obj) return new Response("Not found", { status: 404 });
    return new Response(obj.body, {
      headers: { "Content-Type": "application/json" },
    });
  },
};
```

Gotowy przykład: [`examples/worker/`](examples/worker/)

---

## 13. Najczęstsze błędy

| Błąd | Przyczyna | Rozwiązanie |
|---|---|---|
| `InvalidAccessKeyId` | Użyto głównego tokenu API Cloudflare zamiast tokenu R2 | Utwórz dedykowany token R2 (Krok 4) |
| `403 Forbidden` na publicznym URL-u | Publiczny dostęp nie jest włączony | Bucket → Settings → włącz Custom Domain lub r2.dev (Krok 8) |
| `NoSuchBucket` | Zła nazwa bucketa lub zły endpoint | Sprawdź `R2_BUCKET` i `R2_ENDPOINT` |
| `SignatureDoesNotMatch` | Zły `region` (ma być `auto`) lub brak `https://` w endpoincie | `region: "auto"`, endpoint z `https://` |
| CORS error w przeglądarce | Brak CORS na buckecie | Krok 9 |
| JSON pobiera się jako plik zamiast wyświetlić | Brak `ContentType: "application/json"` przy zapisie | Ustaw ContentType przy PutObject |
| Custom domain `Initializing` od dawna | Domena nie jest w Cloudflare | Dodaj domenę do Cloudflare (DNS) albo użyj CNAME setup |

---

## 14. Limity i ceny

**Darmowy limit (co miesiąc, Standard):**
- Przechowywanie: **10 GB-mies.**
- Zapisy (Class A: Put, List, Copy): **1 mln**
- Odczyty (Class B: Get, Head): **10 mln**
- Egress (pobieranie): **za darmo, bez limitu**
- Usuwanie: za darmo

**Płatne (powyżej limitu):**
- Przechowywanie: $0.015 / GB-mies. (od 1.01.2027 nowi klienci: $0.0185)
- Class A: $4.50 / mln
- Class B: $0.36 / mln

**Limity techniczne:**
- Max rozmiar obiektu: ~5 TiB (multipart), pojedynczy upload: ~5 GiB
- Max długość klucza: 1024 bajty
- Zapisy do tego samego klucza: 1/s (ważne przy częstym nadpisywaniu jednego JSON-a!)
- Custom domains na bucket: 100

> ⚠️ **Uwaga o nadpisywaniu:** jeśli często aktualizujesz ten sam plik `config.json`, limit 1 zapisu/s na klucz może Cię ograniczyć. Rozwiązanie: wersjonuj klucze (`config/2026-01-01T12-00.json`) albo trzymaj jeden „wskaźnik" na najnowszy plik.

---

## Linki oficjalne

| Co | Link |
|---|---|
| Panel Cloudflare (logowanie) | https://dash.cloudflare.com/ |
| Rejestracja konta | https://dash.cloudflare.com/sign-up |
| R2 — strona główna dokumentacji | https://developers.cloudflare.com/r2/ |
| R2 — szybki start (dashboard) | https://developers.cloudflare.com/r2/get-started/ |
| R2 — S3 API (klucze, endpoint, przykłady Node/Python) | https://developers.cloudflare.com/r2/get-started/s3/ |
| R2 — wszystkie API (Workers / S3 / REST) | https://developers.cloudflare.com/r2/api/ |
| R2 — tworzenie bucketów | https://developers.cloudflare.com/r2/buckets/create-buckets/ |
| R2 — publiczne buckety (r2.dev + custom domain) | https://developers.cloudflare.com/r2/buckets/public-buckets/ |
| R2 — Presigned URLs | https://developers.cloudflare.com/r2/api/s3/presigned-urls/ |
| R2 — CORS | https://developers.cloudflare.com/r2/buckets/cors/ |
| R2 — Workers API (binding) | https://developers.cloudflare.com/r2/api/workers/ |
| R2 — lokalizacja danych (EU / regiony) | https://developers.cloudflare.com/r2/reference/data-location/ |
| R2 — cennik | https://developers.cloudflare.com/r2/pricing/ |
| R2 — limity | https://developers.cloudflare.com/r2/limits/ |
| Wrangler CLI (instalacja) | https://developers.cloudflare.com/workers/wrangler/install-and-update/ |
| AWS SDK dla JavaScript v3 | https://docs.aws.amazon.com/sdk-for-javascript/v3/developer-guide/ |
| boto3 (Python) | https://boto3.amazonaws.com/v1/documentation/api/latest/guide/quickstart.html |

---

## Gotowe przykłady w tym repo

| Plik | Opis |
|---|---|
| [`.env.example`](.env.example) | Szablon zmiennych środowiskowych |
| [`examples/node/json-r2.js`](examples/node/json-r2.js) | Node.js: zapis / odczyt / lista / usuwanie JSON + presigned URL |
| [`examples/node/package.json`](examples/node/package.json) | Zależności Node |
| [`examples/python/json-r2.py`](examples/python/json-r2.py) | Python (boto3): to samo w Pythonie |
| [`examples/worker/worker.js`](examples/worker/worker.js) | Cloudflare Worker z bindingiem R2 (bez kluczy S3) |
| [`examples/worker/wrangler.toml`](examples/worker/wrangler.toml) | Konfiguracja Workera |

**Szybki start z przykładami:**
```bash
# 1. Uzupełnij .env swoimi wartościami z Kroku 5
cp .env.example .env   # i edytuj plik

# 2a. Node.js
cd examples/node && npm install && node json-r2.js

# 2b. Python
cd examples/python && pip install boto3 python-dotenv && python json-r2.py
```
