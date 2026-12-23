#!/usr/bin/env bash
# Cài freefall-live / freefall-ptt trên Linux (GNOME Wayland). Không cần sudo.
#   scripts/linux-live/install.sh            brain + client + lệnh
#   scripts/linux-live/install.sh --ear      thêm model nghe tiếng Việt tại máy (71 MB)
#   scripts/linux-live/install.sh --chrome   thêm phần nối với tiện ích Chrome
set -euo pipefail
here="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
repo="$(cd "$here/../.." && pwd)"
ear=0 chrome=0
for arg in "$@"; do
  case "$arg" in
    --ear) ear=1 ;;
    --chrome) chrome=1 ;;
    *) echo "Không hiểu: $arg" >&2; exit 2 ;;
  esac
done

missing=""
for tool in uv cargo clang pkg-config pw-record aplay wpctl wl-copy notify-send; do
  command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
command -v pkg-config >/dev/null 2>&1 && ! pkg-config --exists libpipewire-0.3 && missing="$missing libpipewire-0.3-dev"
if [ -n "$missing" ]; then
  echo "Còn thiếu:$missing" >&2
  echo "Xem HUONG-DAN-LINUX.md, mục Chuẩn bị." >&2
  exit 1
fi

echo "== Brain (Python)"
[ -x "$repo/.venv/bin/python" ] || uv venv --python 3.13 "$repo/.venv"
uv pip install --quiet --python "$repo/.venv/bin/python" -e "$repo[live-linux]"

echo "== Client (Rust)"
CARGO_TARGET_DIR="$repo/clients/target" cargo build --release --locked \
  --manifest-path "$repo/clients/Cargo.toml" -p freefall-linux --features pipewire
lib="$HOME/.local/lib/freefall-live"
mkdir -p "$lib" "$HOME/.local/bin" "$HOME/.config/freefall"
# Copy aside, then rename: the client may be running.
cp "$repo/clients/target/release/freefall-linux" "$lib/.freefall-linux.new"
mv "$lib/.freefall-linux.new" "$lib/freefall-linux"

echo "== Lệnh"
for name in freefall-live freefall-ptt freefall-ptt-test; do
  dest="$HOME/.local/bin/$name"
  if [ -e "$dest" ] && [ ! -L "$dest" ]; then
    mv "$dest" "$dest.bak"
    echo "Đã giữ bản cũ ở $dest.bak"
  fi
  ln -sfn "$here/$name" "$dest"
done
[ -e "$HOME/.config/freefall/live-notes.md" ] || cp "$here/live-notes.example.md" "$HOME/.config/freefall/live-notes.md"

[ "$ear" = 1 ] && "$repo/.venv/bin/python" -m freefall.live.ear
[ "$chrome" = 1 ] && "$repo/.venv/bin/python" -I "$repo/src/freefall/live/page.py" install

echo "Xong. Chạy: freefall-ptt   (thử không bấm gì: freefall-ptt --mode dry-run)"
