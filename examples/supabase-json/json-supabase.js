/**
 * Supabase Storage jako magazyn plikow JSON (BEZ karty)
 *
 * Przygotowanie:
 *   1. https://supabase.com/dashboard -> New project
 *   2. Storage -> New bucket "jsony" (Public lub prywatny)
 *   3. Settings -> API -> skopiuj Project URL + klucz do .env
 *
 * Uruchomienie:
 *   npm install @supabase/supabase-js dotenv
 *   node json-supabase.js
 */
import { createClient } from "@supabase/supabase-js";
import "dotenv/config";

const supabase = createClient(process.env.SUPABASE_URL, process.env.SUPABASE_KEY);
const BUCKET = "jsony";

async function main() {
  // ---------- 1) ZAPISZ JSON ----------
  const dane = { id: 123, imie: "Jan", rola: "admin" };
  const { error: upErr } = await supabase.storage
    .from(BUCKET)
    .upload("users/123.json", JSON.stringify(dane, null, 2), {
      contentType: "application/json",
      upsert: true, // nadpisz jesli istnieje
    });
  if (upErr) throw upErr;
  console.log("✅ Zapisano users/123.json");

  // ---------- 2) ODCZYTAJ JSON ----------
  const { data, error: dlErr } = await supabase.storage
    .from(BUCKET)
    .download("users/123.json");
  if (dlErr) throw dlErr;
  console.log("📖 Odczytano:", JSON.parse(await data.text()));

  // ---------- 3) PUBLICZNY URL (tylko jesli bucket jest Public) ----------
  const { data: pub } = supabase.storage.from(BUCKET).getPublicUrl("users/123.json");
  console.log("🔗 Publiczny URL:", pub.publicUrl);

  // ---------- 4) LISTUJ ----------
  const { data: files } = await supabase.storage.from(BUCKET).list("users");
  console.log("📂 Pliki w users/:", files?.map((f) => f.name));

  // ---------- 5) USUN ----------
  // await supabase.storage.from(BUCKET).remove(["users/123.json"]);
}

main().catch((e) => {
  console.error("❌", e.message);
  process.exit(1);
});
