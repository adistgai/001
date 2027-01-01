# Alternatywy dla Cloudflare R2 BEZ podawania karty kredytowej

> **R2 wymaga karty** do aktywacji (nawet na darmowy limit). Poniżej 5 sprawdzonych zamienników, które działają **bez karty** i nadają się na magazyn plików JSON.

---

## Szybki wybór — co wybrać?

| Twoja sytuacja | Wybierz | Dlaczego |
|---|---|---|
| **Publiczny JSON** (konfig, dane statyczne, lista produktów) | **#1 GitHub + jsDelivr** | 100% za darmo, bez limitu transferu, CDN na całym świecie |
| **Prywatny JSON** (klucz → wartość), już masz konto Cloudflare | **#2 Cloudflare KV** | Bez karty na planie Workers Free, 1 GB, 100k odczytów/dzień |
| **JSON + baza danych + logowanie użytkowników** | **#3 Supabase** | Bez karty, 1 GB plików + 500 MB bazy Postgres, gotowe API |
| **Masz projekt na Vercel (Hobby)** | **#4 Vercel Blob** | Bez karty, 1 GB plików, 10 GB transferu |
| **Chcesz 1:1 zamiennik R2 (to samo API S3)** | **#5 Tigris / Backblaze B2** | Bez karty, ten sam kod S3 co w R2, tylko inny endpoint |

---

## #1 GitHub jako magazyn JSON ⭐ NAJPROSTSZE

**Kiedy:** JSON jest publiczny (każdy może go pobrać). Np. `config.json`, `produkty.json`, `ustawienia.json`.

**Zalety:** bez karty, bez limitu transferu, historia wersji (Git), CDN przez jsDelivr.
**Wady:** tylko publiczne dane, zapis wymaga commita (nie nadaje się do danych prywatnych / często zmienianych przez użytkowników).

### Krok po kroku

**1. Utwórz repozytorium (publiczne)**
- https://github.com/new → nazwa np. `moje-jsony` → **Public** → Create

**2. Dodaj plik JSON**
- W repo: **Add file → Create new file** → nazwa `users/123.json` (możesz tworzyć „foldery" przez `/` w nazwie) → wklej JSON → **Commit changes**

**3. Odczytaj JSON z kodu — 2 sposoby:**

**Sposób A — przez jsDelivr CDN (zalecany, szybki, z cache):**
```
https://cdn.jsdelivr.net/gh/TWOJ-USER/moje-jsony@main/users/123.json
```
```js
const dane = await fetch("https://cdn.jsdelivr.net/gh/TWOJ-USER/moje-jsony@main/users/123.json").then(r => r.json());
```

**Sposób B — przez raw.githubusercontent.com (bezpośrednio z Gita):**
```
https://raw.githubusercontent.com/TWOJ-USER/moje-jsony/main/users/123.json
```

> ⚠️ jsDelivr cache'uje do ~12h. Jeśli zmienisz JSON i chcesz widzieć zmianę od razu, dodaj `?v=2` albo poczekaj. Do odczytu „na żywo" używaj `raw.githubusercontent.com`.

**4. Zapis z kodu (przez GitHub API) — opcjonalnie**

Jeśli Twoja aplikacja ma **zapisywać** JSON do repo, potrzebujesz tokenu PAT:
- GitHub → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate**
- Uprawnienia: **Contents: Read and write** tylko dla tego repo

```js
// Zapis JSON do GitHub przez API (Node.js, bez dodatkowych bibliotek)
const TOKEN = process.env.GITHUB_TOKEN;
const OWNER = "TWOJ-USER", REPO = "moje-jsony";

async function zapiszJSON(sciezka, dane) {
  // 1. Pobierz aktualny SHA pliku (jeśli istnieje)
  const getRes = await fetch(`https://api.github.com/repos/${OWNER}/${REPO}/contents/${sciezka}`, {
    headers: { Authorization: `Bearer ${TOKEN}`, Accept: "application/vnd.github+json" },
  });
  const sha = getRes.ok ? (await getRes.json()).sha : undefined;

  // 2. Zapisz nową wersję
  const res = await fetch(`https://api.github.com/repos/${OWNER}/${REPO}/contents/${sciezka}`, {
    method: "PUT",
    headers: { Authorization: `Bearer ${TOKEN}`, Accept: "application/vnd.github+json" },
    body: JSON.stringify({
      message: `Aktualizacja ${sciezka}`,
      content: Buffer.from(JSON.stringify(dane, null, 2)).toString("base64"),
      sha, // wymagane przy aktualizacji, pomijamy przy tworzeniu
    }),
  });
  if (!res.ok) throw new Error(await res.text());
  console.log("✅ Zapisano", sciezka);
}
```

Gotowy przykład: [`examples/github-json/json-github.js`](examples/github-json/json-github.js)

**Linki:**
- Tworzenie repo: https://github.com/new
- jsDelivr (CDN dla Gita): https://www.jsdelivr.com/docs/data.jsdelivr.com
- GitHub Contents API: https://docs.github.com/en/rest/repos/contents
- Fine-grained PAT: https://github.com/settings/tokens?type=beta

---

## #2 Cloudflare KV — JSON bez karty (jeśli już masz Cloudflare)

**Kiedy:** JSON jest **prywatny** (klucz → wartość), np. ustawienia aplikacji, sesje, cache. Już masz konto Cloudflare, ale nie chcesz podawać karty dla R2.

**Kluczowa różnica:** R2 wymaga karty, ale **Cloudflare Workers Free (KV + D1) NIE wymaga karty** [1](https://freetier.co/articles/cloudflare-d1-free-tier-limits-pricing-and-alternatives). KV to magazyn klucz-wartość — idealny zamiennik „plików JSON" (każdy klucz = jeden JSON).

**Darmowy limit KV:** 1 GB przechowywania, 100k odczytów/dzień, 1k zapisów/dzień [4](https://free-tier.eplus.dev/service/cloudflare-kv/). Limit zapisów 1k/dzień to główne ograniczenie — do rzadko zmienianych JSON-ów w zupełności wystarczy.

### Krok po kroku

**1. Zainstaluj Wrangler i zaloguj się**
```bash
npm install -g wrangler
npx wrangler login
```

**2. Utwórz namespace KV**
```bash
npx wrangler kv namespace create JSON_STORE
```
Skopiuj zwrócone `id` (np. `a1b2c3d4...`).

**3. Podłącz do Workera (`wrangler.toml`)**
```toml
[[kv_namespaces]]
binding = "JSON_STORE"
id = "a1b2c3d4twoje-id-z-kroku-2"
```

**4. Używaj w Workerze**
```js
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const key = url.pathname.slice(1); // np. "users/123"

    if (request.method === "PUT") {
      const body = await request.json();
      await env.JSON_STORE.put(key, JSON.stringify(body));
      return Response.json({ ok: true });
    }
    const val = await env.JSON_STORE.get(key, "json"); // "json" = automatyczny JSON.parse
    if (!val) return new Response("Not found", { status: 404 });
    return Response.json(val);
  },
};
```

Gotowy przykład: [`examples/cloudflare-kv/`](examples/cloudflare-kv/)

**Linki:**
- KV — dokumentacja: https://developers.cloudflare.com/kv/
- KV — cennik i limity: https://developers.cloudflare.com/kv/platform/pricing/
- Workers Free (bez karty): https://developers.cloudflare.com/workers/platform/pricing/
- D1 (alternatywa SQL, 5 GB, bez karty): https://developers.cloudflare.com/d1/

> **KV vs D1:** KV = proste klucz-wartość (jak pliki JSON). D1 = pełna baza SQL SQLite (5 GB, 5 mln odczytów/dzień, bez karty [1](https://freetier.co/articles/cloudflare-d1-free-tier-limits-pricing-and-alternatives)). Jeśli Twoje JSON-y mają strukturę tabelaryczną — rozważ D1.

---

## #3 Supabase — JSON + baza + pliki, bez karty

**Kiedy:** potrzebujesz czegoś więcej niż plików — np. logowania użytkowników, tabeli, prywatnych plików.

**Darmowy limit:** 1 GB plików (Storage), 500 MB bazy Postgres na projekt, 2 aktywne projekty, 5 GB transferu [2](https://supabase.com/pricing). **Bez karty, bez limitu czasowego** [3](https://www.itpathsolutions.com/supabase-free-tier-limits). ⚠️ Projekt pauzuje po 7 dniach bez aktywności (wznawiasz jednym kliknięciem w panelu).

### Krok po kroku

**1. Załóż konto i projekt**
- https://supabase.com/dashboard → **New project** → nazwa + hasło do bazy → Create (poczekaj ~2 min)

**2. Skopiuj klucze**
- Projekt → **Settings → API** → skopiuj:
  - **Project URL** (`https://xxxx.supabase.co`)
  - **anon public key** (do odczytu) lub **service_role key** (do zapisu z serwera)

**3. Utwórz bucket na pliki JSON**
- Projekt → **Storage → New bucket** → nazwa `jsony` → **Public** (jeśli JSON ma być publiczny) lub prywatny → Create

**4. Zapisz / odczytaj JSON z kodu**
```js
import { createClient } from "@supabase/supabase-js";

const supabase = createClient(process.env.SUPABASE_URL, process.env.SUPABASE_KEY);

// ZAPIS JSON jako plik
await supabase.storage.from("jsony").upload("users/123.json",
  JSON.stringify({ id: 123, imie: "Jan" }),
  { contentType: "application/json", upsert: true });

// ODCZYT JSON
const { data } = await supabase.storage.from("jsony").download("users/123.json");
const dane = JSON.parse(await data.text());

// Publiczny URL (jeśli bucket publiczny)
const { data: { publicUrl } } = supabase.storage.from("jsony").getPublicUrl("users/123.json");
```

Gotowy przykład: [`examples/supabase-json/json-supabase.js`](examples/supabase-json/json-supabase.js)

**Linki:**
- Rejestracja: https://supabase.com/dashboard
- Cennik (Free $0): https://supabase.com/pricing
- Storage — dokumentacja: https://supabase.com/docs/guides/storage
- JS SDK: https://supabase.com/docs/reference/javascript/storage

---

## #4 Vercel Blob — jeśli masz projekt na Vercel

**Kiedy:** Twoja aplikacja już działa na Vercel (plan Hobby).

**Darmowy limit Hobby:** 1 GB plików, 10 GB transferu, 10k prostych + 2k zaawansowanych operacji [1](https://vercel.com/docs/vercel-blob/usage-and-pricing). **Hobby nie wymaga karty** [2](https://zplatform.ai/guides/is-vercel-free/). ⚠️ Hobby tylko do projektów niekomercyjnych; po przekroczeniu limitu Blob pauzuje na 30 dni (bez rachunku).

### Krok po kroku

**1. Zainstaluj SDK**
```bash
npm install @vercel/blob
```

**2. Utwórz Blob Store**
- Vercel Dashboard → Twój projekt → **Storage → Create → Blob Store** → nazwa → Create
- Skopiuj `BLOB_READ_WRITE_TOKEN` (Project → Settings → Environment Variables)

**3. Zapisz / odczytaj JSON**
```js
import { put, list } from "@vercel/blob";

// ZAPIS
const blob = await put("users/123.json",
  JSON.stringify({ id: 123, imie: "Jan" }),
  { access: "public", contentType: "application/json" });
console.log(blob.url); // publiczny URL do JSON-a

// ODCZYT
const dane = await fetch(blob.url).then(r => r.json());

// LISTA
const { blobs } = await list({ prefix: "users/" });
```

Gotowy przykład: [`examples/vercel-blob/json-vercel-blob.js`](examples/vercel-blob/json-vercel-blob.js)

**Linki:**
- Vercel Blob — dokumentacja: https://vercel.com/docs/vercel-blob
- Cennik i limity: https://vercel.com/docs/vercel-blob/usage-and-pricing
- Dashboard: https://vercel.com/dashboard

---

## #5 Tigris / Backblaze B2 — zamiennik R2 1:1 (API S3), bez karty

**Kiedy:** chcesz **ten sam kod co do R2** (SDK S3), tylko bez karty. Zmieniasz wyłącznie endpoint i klucze.

| Usługa | Darmowy limit | Karta? | Endpoint |
|---|---|---|---|
| **Tigris** | 5 GB + 10k zapisów + 100k odczytów/mies., egress $0 [1](https://rilavek.com/resources/free-s3-compatible-object-storage-2026) | **Nie** [1](https://rilavek.com/resources/free-s3-compatible-object-storage-2026) | `https://fly.storage.tigris.dev` |
| **Backblaze B2** | 10 GB, operacje API za darmo, egress za darmo do 3× pojemności [2](https://hackceleration.com/labs/free/object-storage) | **Nie** [2](https://hackceleration.com/labs/free/object-storage) | `https://f001.backblazeb2.com` (zależy od regionu) |

### Tigris — krok po kroku
1. Rejestracja: https://www.tigrisdata.com/ (bez karty)
2. **Create bucket** → nazwa
3. **Create access key** → skopiuj Access Key ID + Secret
4. W kodzie z przykładu R2 zamień tylko:
```js
const s3 = new S3Client({
  region: "auto",
  endpoint: "https://fly.storage.tigris.dev", // <-- zamiast R2
  credentials: { accessKeyId: "...", secretAccessKey: "..." },
});
```
Reszta kodu (PutObject / GetObject z `ContentType: "application/json"`) zostaje **identyczna**.

### Backblaze B2 — krok po kroku
1. Rejestracja: https://www.backblaze.com/cloud-storage (bez karty)
2. **Buckets → Create a Bucket** → nazwa, **Public** (jeśli JSON publiczny)
3. **Application Keys → Add a Key** → uprawnienia tylko do tego bucketa
4. W kodzie zamień endpoint na swój z panelu B2 (np. `https://f001.backblazeb2.com`) i klucze B2.

**Linki:**
- Tigris: https://www.tigrisdata.com/ · Dokumentacja: https://www.tigrisdata.com/docs/
- Backblaze B2: https://www.backblaze.com/cloud-storage · Dokumentacja S3: https://www.backblaze.com/docs/cloud-storage/s3-compatible-api

---

## Porównanie w jednym miejscu

| Usługa | Karta? | Pliki (storage) | Transfer | Prywatne pliki? | Najlepsza do |
|---|---|---|---|---|---|
| GitHub + jsDelivr | ❌ Nie | ~bez limitu* | bez limitu (CDN) | ❌ Tylko publiczne | Publiczny JSON, config |
| Cloudflare KV | ❌ Nie | 1 GB | 100k odczytów/dzień | ✅ Tak | Prywatny JSON klucz-wartość |
| Cloudflare D1 | ❌ Nie | 5 GB | 5 mln odczytów/dzień | ✅ Tak | Dane tabelaryczne (SQL) |
| Supabase | ❌ Nie | 1 GB + 500 MB bazy | 5 GB/mies. | ✅ Tak | Aplikacja z bazą i auth |
| Vercel Blob | ❌ Nie (Hobby) | 1 GB | 10 GB/mies. | ✅ Tak | Projekt już na Vercel |
| Tigris | ❌ Nie | 5 GB | bez limitu ($0) | ✅ Tak | Zamiennik R2 (S3 API) |
| Backblaze B2 | ❌ Nie | 10 GB | 3× pojemności za darmo | ✅ Tak | Zamiennik R2 (S3 API) |
| Cloudflare R2 | ✅ **Tak** | 10 GB | bez limitu ($0) | ✅ Tak | Produkcja na dużą skalę |

\* GitHub: limit rozmiaru pliku 100 MB (twardy), repo zalecane < 1 GB — dla plików JSON w zupełności wystarczy.

---

## Moja rekomendacja

1. **JSON publiczny?** → **GitHub + jsDelivr** (5 minut roboty, zero kosztów, zero karty)
2. **JSON prywatny, masz Cloudflare?** → **Cloudflare KV** (bez karty, działa od razu z Workerem)
3. **Potrzebujesz bazy + plików?** → **Supabase**
4. **Chcesz tylko podmienić R2 na coś bez karty?** → **Tigris** (ten sam kod S3)

Jeśli powiesz, do czego dokładnie potrzebujesz JSON-a (publiczny/prywatny, ile plików, jak często się zmienia), dopasuję wybór i przygotuję gotową konfigurację pod Twój projekt.
