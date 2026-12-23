# Điều khiển máy Linux bằng giọng nói (tiếng Việt)

Phần này được thêm vào freefall để ra lệnh cho máy bằng tiếng Việt, có chen từ
tiếng Anh. Mới chạy thử trên **Ubuntu 26.04, GNOME 50 (Wayland)**, không cần GPU.

Có hai cách dùng:

| Lệnh | Cách hoạt động | Gửi lên Google |
|---|---|---|
| `freefall-ptt` (nên dùng) | Giữ `Ctrl+Alt+Space` rồi nói | Chỉ âm thanh lúc bấm phím; ảnh màn hình khi cần |
| `freefall-live` | Nghe và nhìn liên tục, có giọng trả lời | Mic và màn hình suốt phiên, tốn hơn nhiều |

## 1. Chuẩn bị

```bash
sudo apt install clang pkg-config libpipewire-0.3-dev pipewire-bin alsa-utils \
  wireplumber wl-clipboard libnotify-bin xdg-desktop-portal-gnome
```

Cài thêm [Rust](https://rustup.rs) (bản ổn định, CI dùng 1.98.1) và
[uv](https://docs.astral.sh/uv/).

## 2. API key

Lấy key Gemini ở <https://aistudio.google.com/apikey>, rồi lưu vào một file chỉ
bạn đọc được:

```bash
mkdir -p ~/.config/freefall
(umask 077; read -rsp "Dán key Gemini: " k; echo "GEMINI_API_KEY=$k" > ~/.config/freefall/gemini.env)
```

Đừng bỏ key vào thư mục repo.

## 3. Cài đặt

```bash
git clone -b linux-live-mode https://github.com/H-thanh0603/dieuKhien_GiongNoi.git
cd dieuKhien_GiongNoi
scripts/linux-live/install.sh --ear --chrome
```

- `--ear`: tải model nghe tiếng Việt chạy tại máy (Gipformer, 71 MB). Nên có.
  Model này [chỉ được dùng phi thương mại](https://huggingface.co/g-group-ai-lab/gipformer1.5-68M-rnnt).
- `--chrome`: chuẩn bị phần nối với tiện ích Chrome (xem mục 6).

Lệnh được đặt trong `~/.local/bin`, trỏ về thư mục repo: đừng xóa hay dời thư
mục này sau khi cài.

## 4. Chạy

Cách dễ nhất: mở ứng dụng **Freefall giọng nói** trong danh sách ứng dụng (hoặc
gõ `freefall-app`).

- **Bật / Tắt** ở góc trên. Đóng cửa sổ là phiên dừng.
- **Nút mic** ở giữa để nói, hoặc giữ `Ctrl+Alt+Space` khi đang ở cửa sổ khác.
  Đang nghe thì nút chuyển đỏ và nhấp nháy.
- **Lệnh nhanh** bên trái: mở ứng dụng, điều khiển tab, video YouTube. Bấm một ô
  là chạy; “Bấm theo tên” thì gõ tiếp tên rồi Enter. Cửa sổ hẹp thì cột này ẩn,
  mở bằng nút ở góc trên bên trái.
- Gõ lệnh ở ô dưới. Cửa sổ trả lại ứng dụng bạn đang dùng rồi mới làm, nên khi
  nó bị che thì câu trả lời hiện ở thông báo.
- Công tắc **Chạy thử**: chỉ cho biết sẽ làm gì, không bấm thật (đổi lúc đang bật
  thì phiên khởi động lại).
- Góc dưới: chi phí ước tính hôm nay so với giới hạn ngày.
- **👍 / 👎** dưới mỗi câu trả lời: ghi câu đó và kết quả vào
  `~/.local/state/freefall-live/feedback.jsonl`, để biết lệnh nào hay sai.
- **⚠ màn hình không đổi**: phím hay cú click đã gửi nhưng sau đó không thấy gì
  thay đổi. Máy chỉ bắt được khi màn hình đứng yên, nên lúc video đang chạy thì
  không có cảnh báo này; không có cảnh báo cũng chưa chắc lệnh đã đúng.

Cần thêm: `sudo apt install python3-gi gir1.2-adw-1`.

Hoặc chạy trong terminal:

```bash
freefall-ptt --mode dry-run   # thử trước: chỉ nói nó sẽ làm gì, không bấm
freefall-ptt                  # chạy thật
```

Lần đầu GNOME sẽ hỏi quyền chia sẻ màn hình, điều khiển máy và gán phím tắt.

- **Nói:** giữ `Ctrl+Alt+Space`, hoặc bấm một lần rồi nói và ngừng.
- **Dừng hẳn:** `Super+Esc`, hoặc `Ctrl+C` trong terminal.
- Cũng có thể gõ lệnh ngay trong terminal.

## 5. Nói được gì

- Video YouTube: tạm dừng, nhanh hơn, tốc độ gấp rưỡi, bài tiếp theo, toàn màn
  hình, tắt tiếng, tua tới, tua lại.
- Trình duyệt: mở tab mới, đóng tab, mở lại tab, quay lại, tải lại, cuộn.
- Mở: YouTube, Gmail, Telegram, Chrome, Cài đặt, chess.com, chat.com.
- Việc khác (tìm kiếm, gõ chữ, nhiều bước): một model nhỏ xem màn hình rồi làm.

### Thêm lệnh riêng

`~/.config/freefall/commands.json`:

```json
[
  {"id": "open_github", "say": "mở GitHub", "when": "open GitHub", "open": "https://github.com"},
  {"id": "find_in_page", "say": "tìm trong trang", "when": "open find in page",
   "keys": ["ctrl+f"], "window": "browser"}
]
```

`window` là cửa sổ nhận phím: `youtube`, `browser`, `this_browser` (chỉ khi đang
đứng ở trình duyệt), hoặc bỏ trống cho cửa sổ đang đứng.

Tên riêng hay bị nghe sai thì thêm vào `~/.config/freefall/hotwords.txt`, mỗi
dòng một từ.

## 6. Bấm theo tên trên trang web (Chrome)

Sau khi chạy `install.sh --chrome`: mở `chrome://extensions`, bật **Developer
mode**, chọn **Load unpacked**, chọn thư mục `clients/chrome`. Rồi nói "bấm vào
Đăng ký", "mở video ...". Chi tiết ở [clients/chrome/README.md](clients/chrome/README.md).

## 7. Tự chuyển sang cửa sổ vừa mở

Wayland không cho chương trình chạy nền giành cửa sổ. Để chuyển đúng cửa sổ, cần
extension GNOME **WinRects** (đi kèm `cua-driver`; repo này không chứa nó). Không
có thì freefall thử phím `Super+số` của dock, kém tin cậy hơn, và phím tắt sẽ đi
vào cửa sổ đang đứng.

## 8. Chi phí và riêng tư

- Một lệnh quen tốn khoảng $0,0001. Việc phải xem màn hình tốn hơn. `freefall-live`
  tốn hơn nhiều vì chạy liên tục.
- Giới hạn ước tính: `FREEFALL_LIVE_MAX_USD` (mỗi phiên, mặc định 1),
  `FREEFALL_LIVE_MAX_USD_DAY` (mỗi ngày, mặc định 3). Đây là ước tính trên máy,
  nên đặt thêm giới hạn trong trang quản lý của Google.
- Nhật ký ở `~/.local/state/freefall-live/`, chỉ bạn đọc được, **có lời bạn nói**.
  Trong đó `ptt.jsonl` ghi mỗi lệnh một dòng (lệnh nào được chọn, kết quả ra sao,
  không có lời nói); `feedback.jsonl` chỉ ghi khi bạn bấm 👍 hay 👎.
- Nút gửi, xóa, thanh toán, đăng nhập trên trang web không được bấm hộ.

## 9. Đo trên giọng của bạn

```bash
freefall-ptt-test
```

Đọc 20 câu, không bấm gì. Với một người, mic tai nghe Bluetooth, kết quả là 16/20.

## Hạn chế

- Nghe từ tiếng Anh chen vào còn hay sai, nhất là mic Bluetooth.
- Không nhớ câu trước, nên "mở bài đó" không hiểu.
- Việc nhiều bước và click bằng ảnh màn hình còn yếu.
- Lệnh video chỉ dành cho YouTube, và YouTube phải là tab đang hiện.

## Gỡ

```bash
.venv/bin/python -I src/freefall/live/page.py uninstall
rm ~/.local/bin/freefall-{live,ptt,ptt-test,app}
rm ~/.local/share/applications/org.freefall.App.desktop
rm -r ~/.local/lib/freefall-live ~/.local/share/freefall-live
```
