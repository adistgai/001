"""
Cloudflare R2 = magazyn plikow JSON
Przyklad: zapis / odczyt / lista / usuwanie + presigned URL

Uruchomienie:
    pip install boto3 python-dotenv
    cp ../../.env.example .env   (uzupelnij wartosciami)
    python json-r2.py
"""
import json
import os

import boto3
from dotenv import load_dotenv

load_dotenv()

s3 = boto3.client(
    "s3",
    endpoint_url=os.environ["R2_ENDPOINT"],  # https://<ACCOUNT_ID>.r2.cloudflarestorage.com
    aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
    region_name="auto",  # wymagane przez boto3, R2 ignoruje wartosc
)

BUCKET = os.environ["R2_BUCKET"]


def main():
    # ---------- 1) ZAPISZ JSON ----------
    dane = {"id": 123, "imie": "Jan", "rola": "admin"}
    s3.put_object(
        Bucket=BUCKET,
        Key="users/123.json",
        Body=json.dumps(dane, indent=2),
        ContentType="application/json",
    )
    print("✅ Zapisano users/123.json")

    # ---------- 2) ODCZYTAJ JSON ----------
    obj = s3.get_object(Bucket=BUCKET, Key="users/123.json")
    odczytane = json.loads(obj["Body"].read())
    print("📖 Odczytano:", odczytane)

    # ---------- 3) LISTUJ pliki ----------
    resp = s3.list_objects_v2(Bucket=BUCKET, Prefix="users/")
    print("📂 Pliki w users/:", [o["Key"] for o in resp.get("Contents", [])])

    # ---------- 4) PRESIGNED URL (prywatny dostep, link na 1h) ----------
    url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": BUCKET, "Key": "users/123.json"},
        ExpiresIn=3600,
    )
    print("🔗 Presigned URL (1h):", url)

    # ---------- 5) USUN JSON ----------
    # s3.delete_object(Bucket=BUCKET, Key="users/123.json")
    # print("🗑️ Usunieto users/123.json")


if __name__ == "__main__":
    main()
