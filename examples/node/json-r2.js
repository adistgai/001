/**
 * Cloudflare R2 = magazyn plikow JSON
 * Przyklad: zapis / odczyt / lista / usuwanie + presigned URL
 *
 * Uruchomienie:
 *   npm install
 *   cp ../../.env.example .env   (uzupelnij wartosciami)
 *   node json-r2.js
 */
import {
  S3Client,
  PutObjectCommand,
  GetObjectCommand,
  ListObjectsV2Command,
  DeleteObjectCommand,
} from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import "dotenv/config";

const s3 = new S3Client({
  region: "auto", // wymagane przez SDK, R2 ignoruje wartosc
  endpoint: process.env.R2_ENDPOINT, // https://<ACCOUNT_ID>.r2.cloudflarestorage.com
  credentials: {
    accessKeyId: process.env.R2_ACCESS_KEY_ID,
    secretAccessKey: process.env.R2_SECRET_ACCESS_KEY,
  },
});

const BUCKET = process.env.R2_BUCKET;

async function main() {
  // ---------- 1) ZAPISZ JSON ----------
  const dane = {
    id: 123,
    imie: "Jan",
    rola: "admin",
    zapisano: new Date().toISOString(),
  };

  await s3.send(
    new PutObjectCommand({
      Bucket: BUCKET,
      Key: "users/123.json",
      Body: JSON.stringify(dane, null, 2),
      ContentType: "application/json",
    })
  );
  console.log("✅ Zapisano users/123.json");

  // ---------- 2) ODCZYTAJ JSON ----------
  const res = await s3.send(
    new GetObjectCommand({ Bucket: BUCKET, Key: "users/123.json" })
  );
  const tekst = await res.Body.transformToString();
  const odczytane = JSON.parse(tekst);
  console.log("📖 Odczytano:", odczytane);

  // ---------- 3) LISTUJ pliki ----------
  const lista = await s3.send(
    new ListObjectsV2Command({ Bucket: BUCKET, Prefix: "users/" })
  );
  console.log(
    "📂 Pliki w users/:",
    lista.Contents?.map((o) => o.Key) ?? []
  );

  // ---------- 4) PRESIGNED URL (prywatny dostep, link na 1h) ----------
  const url = await getSignedUrl(
    s3,
    new GetObjectCommand({ Bucket: BUCKET, Key: "users/123.json" }),
    { expiresIn: 3600 }
  );
  console.log("🔗 Presigned URL (1h):", url);

  // ---------- 5) USUN JSON ----------
  // await s3.send(new DeleteObjectCommand({ Bucket: BUCKET, Key: "users/123.json" }));
  // console.log("🗑️ Usunieto users/123.json");
}

main().catch((err) => {
  console.error("❌ Blad:", err.message);
  console.error("Sprawdz .env (R2_ENDPOINT, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET)");
  process.exit(1);
});
