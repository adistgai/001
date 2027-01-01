#!/usr/bin/env bash
#
# Publikuje archiwum jako asset GitHub Release (archiwum NIE trafia do historii Gita).
#
# Uzycie:
#   ./scripts/publish-archive.sh <katalog-do-spakowania> [tag]
#
# Przyklad:
#   ./scripts/publish-archive.sh dane archiwum-2026
#
# Wymagania: git, tar, sha256sum (lub shasum), gh (zalogowany: gh auth status)
#
set -euo pipefail

SRC_DIR="${1:-}"
TAG="${2:-archiwum-$(date +%Y%m%d)}"
OUT_DIR="archiwum"

if [[ -z "$SRC_DIR" ]]; then
  echo "Uzycie: $0 <katalog-do-spakowania> [tag]" >&2
  exit 1
fi

if [[ ! -d "$SRC_DIR" ]]; then
  echo "BLAD: katalog '$SRC_DIR' nie istnieje." >&2
  exit 1
fi

command -v tar >/dev/null || { echo "BLAD: brak tar" >&2; exit 1; }
command -v gh  >/dev/null || { echo "BLAD: brak gh (https://cli.github.com)" >&2; exit 1; }

gh auth status >/dev/null 2>&1 || { echo "BLAD: nie jestes zalogowany. Uruchom: gh auth login" >&2; exit 1; }

mkdir -p "$OUT_DIR"
ARCHIVE="$OUT_DIR/archiwum-$(date +%Y%m%d).tar.gz"

echo "==> Pakuje '$SRC_DIR' -> $ARCHIVE"
tar -czf "$ARCHIVE" "$SRC_DIR"

SIZE_MB=$(( $(wc -c < "$ARCHIVE") / 1024 / 1024 ))
echo "==> Rozmiar: ${SIZE_MB} MB"

# GitHub: max 2 GiB na plik w release. Powyzej 2 GiB trzeba dzielic.
if (( SIZE_MB > 1900 )); then
  echo "UWAGA: plik blisko/powyzej limitu 2 GiB dla assetu Release." >&2
  echo "       Podziel go, np.: split -b 1800m \"$ARCHIVE\" \"$ARCHIVE.part.\"" >&2
  exit 1
fi

# Suma kontrolna - pozwala sprawdzic integralnosc po pobraniu
if command -v sha256sum >/dev/null; then
  sha256sum "$ARCHIVE" | tee "$ARCHIVE.sha256"
else
  shasum -a 256 "$ARCHIVE" | tee "$ARCHIVE.sha256"
fi

echo "==> Tworze release '$TAG' i wgrywam pliki"
gh release create "$TAG" "$ARCHIVE" "$ARCHIVE.sha256" \
  --title "Archiwum $TAG" \
  --notes "Rozmiar: ${SIZE_MB} MB. Integralnosc: sha256sum -c $(basename "$ARCHIVE").sha256"

REPO_SLUG=$(gh repo view --json nameWithOwner -q .nameWithOwner)
echo
echo "✅ Gotowe. Staly link do pobrania:"
echo "   https://github.com/${REPO_SLUG}/releases/download/${TAG}/$(basename "$ARCHIVE")"
echo
echo "Plik '$ARCHIVE' NIE jest w Gicie — katalog 'archiwum/' jest w .gitignore."
