#!/usr/bin/env bash
# Cài freefall-live / freefall-ptt trên Linux (GNOME Wayland). Không cần sudo.
#   scripts/linux-live/install.sh            brain + client + lệnh
#   scripts/linux-live/install.sh --ear      thêm model nghe tiếng Việt tại máy (71 MB)
#   scripts/linux-live/install.sh --chrome   thêm phần nối với tiện ích Chrome
#   scripts/linux-live/install.sh --web      thêm việc nhiều bước trên web (browser-use, ~260 MB)
#   scripts/linux-live/install.sh --hermes   thêm plugin /ff cho Hermes Agent (điều khiển từ Telegram)
#   scripts/linux-live/install.sh --voice    đọc trả lời thành tiếng (giọng tại máy, ~21 MB)
#   scripts/linux-live/install.sh --autostart  mở cửa sổ Freefall khi đăng nhập
set -euo pipefail
here="$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")"
repo="$(cd "$here/../.." && pwd)"
ear=0 chrome=0 web=0 hermes=0 voice=0 autostart=0
for arg in "$@"; do
  case "$arg" in
    --ear) ear=1 ;;
    --chrome) chrome=1 ;;
    --web) web=1 ;;
    --hermes) hermes=1 ;;
    --voice) voice=1 ;;
    --autostart) autostart=1 ;;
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
for name in freefall-live freefall-ptt freefall-ptt-test freefall-app freefall-cmd; do
  dest="$HOME/.local/bin/$name"
  if [ -e "$dest" ] && [ ! -L "$dest" ]; then
    mv "$dest" "$dest.bak"
    echo "Đã giữ bản cũ ở $dest.bak"
  fi
  ln -sfn "$here/$name" "$dest"
done
# Cửa sổ "Freefall" trong danh sách ứng dụng; cần GTK 4 và libadwaita của hệ thống.
if /usr/bin/python3 -c 'import gi; gi.require_version("Adw", "1"); from gi.repository import Adw' 2>/dev/null; then
  apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$apps"
  cat >"$apps/org.freefall.App.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Freefall giọng nói
Comment=Điều khiển máy bằng giọng nói
Exec="$here/freefall-app"
Icon=audio-input-microphone
Terminal=false
Categories=Utility;Accessibility;
DESKTOP
else
  echo "Bỏ qua cửa sổ Freefall: cần python3-gi và gir1.2-adw-1."
fi
[ -e "$HOME/.config/freefall/live-notes.md" ] || cp "$here/live-notes.example.md" "$HOME/.config/freefall/live-notes.md"

[ "$ear" = 1 ] && "$repo/.venv/bin/python" -m freefall.live.ear
[ "$voice" = 1 ] && "$repo/.venv/bin/python" -m freefall.live.speak
if [ "$autostart" = 1 ]; then
  entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/org.freefall.App.desktop"
  starts="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
  mkdir -p "$starts"
  if [ -f "$entry" ]; then cp "$entry" "$starts/"; else echo "Chưa có cửa sổ Freefall để tự mở."; fi
fi
[ "$chrome" = 1 ] && "$repo/.venv/bin/python" -I "$repo/src/freefall/live/page.py" install

if [ "$web" = 1 ]; then
  echo "== Việc nhiều bước trên web"
  venv="${XDG_DATA_HOME:-$HOME/.local/share}/freefall-live/browser-use"
  [ -x "$venv/bin/python" ] || uv venv --python 3.13 "$venv"
  # Giữ ở 0.9: từ 1.0 model tự viết Python chạy trên máy (xem src/freefall/live/web_task.py).
  uv pip install --quiet --python "$venv/bin/python" browser-use==0.9.7 pydantic-settings==2.16.4
  command -v google-chrome >/dev/null 2>&1 || echo "Cần Google Chrome (hoặc đặt FREEFALL_WEB_CHROME)."
fi
if [ "$hermes" = 1 ]; then
  echo "== Plugin cho Hermes Agent"
  plugin="${HERMES_HOME:-$HOME/.hermes}/plugins/freefall"
  mkdir -p "$plugin"
  cp "$here/hermes-plugin/plugin.yaml" "$here/hermes-plugin/__init__.py" "$plugin/"
  hermes plugins enable freefall
  echo "Khởi động lại gateway để nhận plugin: hermes gateway restart"
fi
command -v agent-desktop >/dev/null 2>&1 ||
  echo "Muốn bấm theo tên trong ứng dụng: npm install -g agent-desktop@1.4.1"

echo "Xong. Mở ứng dụng \"Freefall giọng nói\", hoặc chạy freefall-ptt trong terminal."
