#!/usr/bin/env bash
# Packs the committed code and the built dashboard into one file that deploy/install.sh installs.
# Needs Node.js 20 or newer. The machine that TRINETRA is installed on does not.
set -euo pipefail
cd "$(dirname "$0")/.."
[ -z "$(git status --porcelain)" ] || { echo "Commit your changes first"; exit 1; }
version=${1:-$(date -u +%Y.%m.%d)-$(git rev-parse --short HEAD)}
[[ $version =~ ^[A-Za-z0-9._-]+$ ]] || { echo "Not a usable version: $version"; exit 1; }
out="dist/trinetra-$version.tar.gz"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
(cd web && npm ci && npm run build)
mkdir -p dist "$work/trinetra-$version"
git archive HEAD | tar -x -C "$work/trinetra-$version"
mkdir -p "$work/trinetra-$version/web"
cp -r web/out "$work/trinetra-$version/web/out"
echo "$version" >"$work/trinetra-$version/VERSION"
tar -czf "$out" -C "$work" --owner=0 --group=0 "trinetra-$version"
(cd dist && sha256sum "trinetra-$version.tar.gz" | tee "trinetra-$version.tar.gz.sha256")
echo "Made $out"
