/**
 * Vercel Blob jako magazyn plikow JSON (BEZ karty - plan Hobby)
 *
 * Przygotowanie:
 *   1. Vercel Dashboard -> projekt -> Storage -> Create -> Blob Store
 *   2. Skopiuj BLOB_READ_WRITE_TOKEN do .env
 *
 * Uruchomienie:
 *   npm install @vercel/blob dotenv
 *   node json-vercel-blob.js
 */
import { put, list, del } from "@vercel/blob";
import "dotenv/config";

async function main() {
  // ---------- 1) ZAPISZ JSON ----------
  const blob = await put(
    "users/123.json",
    JSON.stringify({ id: 123, imie: "Jan", rola: "admin" }, null, 2),
    { access: "public", contentType: "application/json" }
  );
  console.log("✅ Zapisano:", blob.url);

  // ---------- 2) ODCZYTAJ JSON ----------
  const dane = await fetch(blob.url).then((r) => r.json());
  console.log("📖 Odczytano:", dane);

  // ---------- 3) LISTUJ ----------
  const { blobs } = await list({ prefix: "users/" });
  console.log("📂 Pliki:", blobs.map((b) => b.pathname));

  // ---------- 4) USUN ----------
  // await del(blob.url);
}

main().catch((e) => {
  console.error("❌", e.message);
  process.exit(1);
});
