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
scripts/linux-live/install.sh --ear --chrome --web
npm install -g agent-desktop@1.4.1
```

- `--ear`: tải model nghe tiếng Việt chạy tại máy (Gipformer, 71 MB). Nên có.
  Model này [chỉ được dùng phi thương mại](https://huggingface.co/g-group-ai-lab/gipformer1.5-68M-rnnt).
- `--chrome`: chuẩn bị phần nối với tiện ích Chrome (xem mục 6).
- `--web`: việc nhiều bước trên web (browser-use, khoảng 260 MB, cần Google Chrome).
- `agent-desktop`: bấm theo tên trong ứng dụng (mục 6).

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
- Việc khác (tìm kiếm, gõ chữ): một model nhỏ xem màn hình rồi làm.
- Việc nhiều bước trên web ("tìm trên YouTube bài của Trúc Nhân rồi bật lên"):
  xem dưới đây.

### Việc nhiều bước trên web

Cần `install.sh --web`. [browser-use](https://github.com/browser-use/browser-use)
làm trong **một Chrome riêng** của Freefall (hồ sơ ở
`~/.local/share/freefall-live/web-profile`), không đăng nhập tài khoản của bạn,
và cửa sổ vẫn mở sau khi xong. Từng bước hiện ra với dấu 🌐. Nói "dừng việc trên
web" để dừng. Mỗi việc ngắn tốn khoảng $0,01–0,02 và mất chừng một phút.

- Nó tự dừng nếu sắp bấm nút gửi, xóa, thanh toán, đăng nhập, hoặc gõ vào ô mật
  khẩu. Đây là chặn theo chữ trên nút, không phải bảo đảm tuyệt đối.
- Muốn nó dùng tài khoản nào thì tự đăng nhập tài khoản đó trong Chrome riêng.
  Lúc đó trang web độc hại có thể dụ nó làm việc bạn không muốn, nên đừng đăng
  nhập tài khoản quan trọng.
- Cố định ở browser-use 0.9: từ bản 1.0, model tự viết mã Python chạy trên máy,
  nên một trang web có thể khiến mã lạ chạy trên máy bạn.
- Đổi model bằng `FREEFALL_WEB_MODEL` (mặc định `gemini-3.5-flash-lite`).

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

### Lệnh chạy ngay, không hỏi Google

Cần tai tại máy. Máy nghe ra **đúng nguyên câu** của một lệnh vô hại ("cuộn
xuống", "toàn màn hình", "mở YouTube"...) thì chạy luôn. Thêm hay bớt một chữ
("đừng cuộn xuống") thì đi đường cũ. "Đóng tab" luôn đi đường cũ. Danh sách câu
ở `src/freefall/live/shortcuts.py`. Máy bạn hay nghe một câu thành chữ khác thì
thêm chữ đó vào `commands.json`:

```json
[{"id": "scroll_down", "phrases": ["vụn xuống"]}]
```

Tắt: `FREEFALL_PTT_LOCAL=0`.

### Việc được nhớ

Một câu không cần nhìn màn hình (ví dụ "tìm ... trên YouTube") dẫn tới cùng một
việc **hai lần** thì lần thứ ba chạy lại ngay, không hỏi Google. Chỉ nhớ mở trang
hoặc ứng dụng và vài phím vô hại, không nhớ bấm chuột, gõ chữ, Enter. Làm sai thì
nói "quên lệnh đó". Câu nói được lưu ở `~/.local/state/freefall-live/learned.json`
(chỉ bạn đọc được); xóa file là quên hết. Tắt: `FREEFALL_PTT_LEARN=0`.

### Ảnh màn hình

Câu bắt đầu bằng "gõ", "tìm", "mở"... và không chỉ vào thứ đang hiện thì model
làm mà chưa xem màn hình, cần thì nó tự xin. Bước kiểm tra cửa sổ sau khi mở vẫn
có thể gửi ảnh. Ảnh gửi ở độ phân giải vừa (khoảng 530 token thay vì 1100); model
đọc sai chữ nhỏ thì đặt `FREEFALL_PTT_MEDIA_RESOLUTION=MEDIA_RESOLUTION_HIGH`.

## 6. Bấm theo tên

### Trên trang web (Chrome)

Sau khi chạy `install.sh --chrome`: mở `chrome://extensions`, bật **Developer
mode**, chọn **Load unpacked**, chọn thư mục `clients/chrome`. Rồi nói "bấm vào
Đăng ký", "mở video ...". Chi tiết ở [clients/chrome/README.md](clients/chrome/README.md).

### Trong ứng dụng khác

Có [agent-desktop](https://github.com/vercel-labs/agent-desktop) thì nói "bấm vào
..." khi đang ở ứng dụng đó: nút, công tắc, mục menu, tab. Dòng trong danh sách
và tên file thì không bấm được kiểu này, model sẽ nhìn màn hình để làm. Ứng dụng
Electron thường không cho đọc nút. Tên các mục trong cửa sổ được gửi lên Google
để chọn. Tắt bằng `FREEFALL_PTT_APPS=0`.

### Telegram (qua Hermes Agent)

Cần [Hermes Agent](https://github.com/NousResearch/hermes-agent) đã nối Telegram.

- **Gửi ra điện thoại:** nói "gửi vào Telegram ...". Việc trên web xong cũng tự
  báo về (tắt bằng `FREEFALL_TELEGRAM_NOTIFY=0`; tắt hẳn bằng
  `FREEFALL_TELEGRAM=0`). Chưa đặt kênh chính thì tin đi vào chat riêng với bot.
- **Ra lệnh từ điện thoại:** `scripts/linux-live/install.sh --hermes`, rồi nhắn
  `/ff tạm dừng`, `/ff mở YouTube`. Lệnh `/ff` không qua model của Hermes;
  freefall vẫn dùng Gemini để hiểu lệnh. Nhắn
  bằng lời thường thì Hermes có thể tự dùng công cụ `freefall_command`.
- Cổng nhận lệnh **mặc định tắt**. Bật bằng `export FREEFALL_REMOTE=1` trong
  `~/.config/freefall/env.sh`, rồi mở lại Freefall. Khi bật, mọi chương trình chạy
  bằng tài khoản của bạn đều gửi được lệnh.
- Freefall phải đang bật trên máy. Lệnh đi qua một socket chỉ tài khoản của bạn
  mở được (`$XDG_RUNTIME_DIR/freefall-cmd/`), không mở cổng mạng nào.
- Ai điều khiển được Telegram của bạn thì điều khiển được máy: hãy bật xác minh
  hai bước cho Telegram.
- Trong terminal cũng dùng được: `freefall-cmd "cuộn xuống"`.

### Hỏi lại trước khi làm

Một cửa sổ "Freefall xin xác nhận" hiện ra, bạn bấm **Cho phép** hoặc **Từ chối**
(không bấm gì thì là từ chối) trước khi:

- bấm nút "OK", "Xác nhận", "Đồng ý", "Confirm", "I agree";
- mở, gõ hoặc giao việc web có địa chỉ trang lạ. Trang quen: Google, YouTube,
  Facebook, GitHub, Wikipedia, ChatGPT, Claude, Telegram... Thêm trang của bạn
  vào `~/.config/freefall/known-sites.txt`, mỗi dòng một tên, ví dụ `vnexpress.net`.

Chưa chặn được: nút chỉ có hình, hoặc được mô tả kiểu "nút màu xanh"; phím Enter
trên hộp thoại; bấm một đường link trên trang dẫn sang trang lạ; việc web tự đi
sang trang khác. Tắt việc hỏi bằng `FREEFALL_LIVE_ASK=0`.

### Nhờ Hermes (việc dài, nhắc lịch)

1. Nói hoặc gõ "nhờ Hermes ...", ví dụ "nhờ Hermes nhắc tôi 9 giờ tối ôn bài".
2. Freefall đọc lại câu sẽ gửi. Nói "đồng ý" để gửi, "hủy" để bỏ. Câu hỏi hết
   hạn sau 2 phút.
3. Kết quả hiện trong cửa sổ và gửi vào Telegram. Hỏi tiếp bằng "hỏi Hermes ...";
   sau 6 giờ không dùng thì bắt đầu cuộc trò chuyện mới.

- Hermes chạy được lệnh trên máy. Không ai duyệt giữa chừng nên lệnh nó coi là
  nguy hiểm sẽ bị chặn, nhưng hãy đọc kỹ câu trước khi đồng ý.
- Lệnh từ Telegram (`/ff`) không được nhờ Hermes hay đồng ý thay bạn.
- "dừng việc của Hermes" để thôi chờ và ngắt lệnh đang chạy. Mỗi lần một việc,
  tối đa 10 phút.
- Model khác mặc định của Hermes: ghi vào `~/.config/freefall/hermes.env` hai
  dòng `FREEFALL_HERMES_MODEL=...` và `FREEFALL_HERMES_PROVIDER=...`.
- Tắt bằng `FREEFALL_HERMES=0`.
- Câu bạn đồng ý gửi đi tới nhà cung cấp model mà Hermes dùng, không chỉ Google.

### Đọc thành tiếng, nhớ câu trước, tự mở khi đăng nhập

- `scripts/linux-live/install.sh --voice`: Freefall đọc câu hỏi lại, câu trả lời
  và lỗi bằng giọng tiếng Việt chạy trên máy. Lệnh làm được ngay thì không đọc.
  Tắt bằng `FREEFALL_SPEAK=0`.
- Vài câu gần nhất (5 phút, chỉ giữ trong bộ nhớ) được gửi kèm khi lệnh cần
  model trợ giúp, để hiểu "cái đó", "làm lại", "cái thứ hai".
- `scripts/linux-live/install.sh --autostart`: mở cửa sổ Freefall khi đăng nhập.
  Tắt: xóa `~/.config/autostart/org.freefall.App.desktop`.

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
- Click bằng ảnh màn hình còn yếu.
- Lệnh video chỉ dành cho YouTube, và YouTube phải là tab đang hiện.

## Gỡ

```bash
.venv/bin/python -I src/freefall/live/page.py uninstall
rm ~/.local/bin/freefall-{live,ptt,ptt-test,app,cmd}
hermes plugins remove freefall   # nếu đã cài --hermes
rm ~/.local/share/applications/org.freefall.App.desktop
rm -r ~/.local/lib/freefall-live ~/.local/share/freefall-live
```
