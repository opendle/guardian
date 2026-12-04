#!/usr/bin/env bash
# Refresh the site screenshots from the real web app and extension (demo data).
# Usage: scripts/showcase.sh [--no-capture]
#   --no-capture  convert the PNGs that web/out and extension/out already have.
# Output: assets/showcase/<scene>-<light|dark>.webp, data/showcase.json, static/og-image.png.
set -euo pipefail

site="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
repo="$(dirname "$site")"
web_shots="$repo/web/out/screenshots"
ext_shots="$repo/extension/out/screenshots"
out="$site/assets/showcase"

# scene  source PNG (without -light/-dark.png)  device scale factor
scenes=(
  "live-desktop       web:live-desktop          2"
  "requests-phone     web:requests-phone        2"
  "timeline-desktop   web:kid-timeline-desktop  2"
  "schedule-desktop   web:group-desktop         2"
  "explain-desktop    web:kid-explain-desktop   2"
  "devices-desktop    web:kid-devices-desktop   2"
  "challenge          ext:challenge             1"
  "block              ext:block-waiting         1"
)

fail() { echo "showcase: $*" >&2; exit 1; }
for tool in cwebp magick python3; do
  command -v "$tool" >/dev/null || fail "$tool missing (brew install webp imagemagick)"
done

if [[ "${1:-}" != "--no-capture" ]]; then
  echo "==> Capture the web app"
  make -C "$repo/web" screenshots
  echo "==> Capture the extension"
  make -C "$repo/extension" screenshots
fi

mkdir -p "$out"
rm -f "$out"/*.webp
json="{"
for line in "${scenes[@]}"; do
  read -r scene src scale <<<"$line"
  case "$src" in
    web:*) dir="$web_shots" ;;
    ext:*) dir="$ext_shots" ;;
  esac
  for theme in light dark; do
    png="$dir/${src#*:}-$theme.png"
    [[ -f "$png" ]] || fail "$png not found: run without --no-capture"
    cwebp -quiet -q 82 -m 6 -sharp_yuv "$png" -o "$out/$scene-$theme.webp"
  done
  size="$(magick identify -format '%w %h' "$dir/${src#*:}-light.png")"
  w="${size% *}" h="${size#* }"
  json+="\"$scene\":{\"width\":$w,\"height\":$h,\"scale\":$scale},"
done
json="${json%,}}"
python3 -c 'import json,sys; print(json.dumps(json.loads(sys.argv[1]), indent=2))' "$json" >"$site/data/showcase.json"

echo "==> Social card"
magick -size 1200x630 xc:'#17201c' \
  \( "$web_shots/live-desktop-light.png" -resize 1080x -crop 1080x570+0+0 +repage \
     \( +clone -alpha extract -fill black -colorize 100 -fill white \
        -draw 'roundrectangle 0,0 1079,600 24,24' \) -alpha off -compose CopyOpacity -composite \) \
  -geometry +60+60 -compose Over -composite -strip "$site/static/og-image.png"

du -sh "$out"
echo "==> Done. Check the pages with: make -C site dev"
