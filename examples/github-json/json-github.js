/**
 * GitHub jako magazyn plikow JSON (BEZ karty)
 *
 * ODCZYT (publiczny, bez tokenu):
 *   https://cdn.jsdelivr.net/gh/USER/REPO@main/users/123.json   (CDN, cache ~12h)
 *   https://raw.githubusercontent.com/USER/REPO/main/users/123.json (na zywo)
 *
 * ZAPIS (wymaga tokenu PAT z uprawnieniem Contents: Read and write):
 *   Ustaw GITHUB_TOKEN w .env
 *
 * Uruchomienie:
 *   node json-github.js
 */
import "dotenv/config";

const OWNER = process.env.GITHUB_OWNER || "TWOJ-USER";
const REPO = process.env.GITHUB_REPO || "moje-jsony";
const BRANCH = "main";
const TOKEN = process.env.GITHUB_TOKEN; // tylko do zapisu

async function odczytajJSON(sciezka) {
  // jsDelivr CDN - szybki, ale cache do ~12h. Dodaj ?v=2 po zmianie pliku.
  const url = `https://cdn.jsdelivr.net/gh/${OWNER}/${REPO}@${BRANCH}/${sciezka}`;
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status} dla ${url}`);
  return res.json();
}

async function zapiszJSON(sciezka, dane) {
  if (!TOKEN) throw new Error("Brak GITHUB_TOKEN w .env (potrzebny tylko do zapisu)");

  const api = `https://api.github.com/repos/${OWNER}/${REPO}/contents/${sciezka}`;
  const headers = {
    Authorization: `Bearer ${TOKEN}`,
    Accept: "application/vnd.github+json",
  };

  // 1. Pobierz SHA istniejacego pliku (wymagany przy aktualizacji)
  const getRes = await fetch(api, { headers });
  const sha = getRes.ok ? (await getRes.json()).sha : undefined;

  // 2. Zapisz nowa wersje
  const res = await fetch(api, {
    method: "PUT",
    headers,
    body: JSON.stringify({
      message: `Aktualizacja ${sciezka}`,
      content: Buffer.from(JSON.stringify(dane, null, 2)).toString("base64"),
      sha,
    }),
  });
  if (!res.ok) throw new Error(await res.text());
  console.log("✅ Zapisano", sciezka);
}

async function main() {
  // ODCZYT
  try {
    const dane = await odczytajJSON("users/123.json");
    console.log("📖 Odczytano users/123.json:", dane);
  } catch (e) {
    console.log("ℹ️ Plik jeszcze nie istnieje:", e.message);
  }

  // ZAPIS (odkomentuj po ustawieniu GITHUB_TOKEN)
  // await zapiszJSON("users/123.json", { id: 123, imie: "Jan", rola: "admin" });
}

main().catch((e) => {
  console.error("❌", e.message);
  process.exit(1);
});
