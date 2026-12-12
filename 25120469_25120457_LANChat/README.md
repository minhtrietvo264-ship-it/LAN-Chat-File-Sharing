# LAN Chat & File Sharing (Python, Socket)

Đồ án môn Mạng máy tính. Ứng dụng chat ngang hàng (P2P) trên dòng lệnh cho mạng LAN, không cần máy chủ.

| Thành viên | MSSV |
|---|---|
| Đoàn Hoàng Việt | 25120469 |
| Võ Minh Triết | 25120457 |

## Chức năng
- **Khám phá bằng UDP broadcast** (cổng 9999): gửi `HELLO` mỗi 3 giây, thấy người online kèm trạng thái `online/away`, xóa người im lặng quá 10 giây, gửi `OFFLINE` khi thoát.
- **Chat TCP nhiều người:** mở nhiều cuộc chat song song, tin của người khác được đếm là chưa đọc; khung bản tin có độ dài nên tiếng Việt có dấu không bị cắt.
- **Gửi file** qua một kết nối TCP riêng (chat vẫn dùng được trong lúc gửi). Tiến độ in ở các mốc 0/25/50/75/100% và hiện liên tục trên thanh trạng thái dưới cùng; bên nhận trả `OK|<size>` hoặc `ERR|<lý do>` nên "Done" nghĩa là file đã lưu thật. File nhận được lưu trong `downloads/`.
- **Giao diện console:** đang gõ dở mà có tin đến thì tin hiện phía trên, phần đã gõ được giữ nguyên.

## Yêu cầu
Python 3.10 trở lên (Windows, macOS, Linux). Thư viện ngoài duy nhất là `prompt_toolkit`.

## Cài đặt
```sh
python -m pip install -r requirements.txt
```
Không cài được `prompt_toolkit` thì vẫn chạy được bằng `--plain` (không bảo toàn dòng đang gõ).

## Chạy
Từ thư mục gốc của dự án:
```sh
python src/main.py --name Viet
```
Tham số: `--name` (bắt buộc, tên hiển thị), `--port` (cổng TCP, mặc định 5000), `--broadcast` (địa chỉ broadcast, mặc định 255.255.255.255), `--plain`.

**Hai máy cùng mạng:** mỗi máy chạy một lệnh với tên khác nhau (có thể cùng cổng 5000):
```sh
python src/main.py --name Viet      # máy 1
python src/main.py --name Triet     # máy 2
```
**Một máy, nhiều cửa sổ:** dùng cổng TCP khác nhau và broadcast loopback:
```sh
python src/main.py --name A --port 5001 --broadcast 127.255.255.255
python src/main.py --name B --port 5002 --broadcast 127.255.255.255
```
Trên macOS, nếu hai bản chạy không thấy nhau với 127.255.255.255 thì dùng broadcast của mạng con Wi-Fi (đã chạy thử: `--broadcast 192.168.1.255`).
Lưu ý khi chạy trên hai máy:
- Hai máy phải cùng mạng con và Wi-Fi không bật "client isolation" (cô lập thiết bị).
- Cho phép Python qua firewall trên mạng riêng tin cậy: UDP 9999 và cổng TCP đang dùng. Không cần tắt firewall.
- Nếu không thấy nhau, thử `--broadcast` bằng địa chỉ broadcast của mạng con (ví dụ 192.168.1.255).

## Lệnh
| Lệnh | Ý nghĩa |
|---|---|
| `/list` | Danh sách người online, số thứ tự, trạng thái, số tin chưa đọc |
| `/chat <tên hoặc số>` | Mở chat hoặc chuyển sang đối tác khác (hiện các tin chưa đọc) |
| nhập văn bản | Gửi tin cho đối tác hiện tại |
| `/send <đường dẫn file>` | Gửi file cho đối tác hiện tại |
| `/leave` | Đóng cuộc chat hiện tại |
| `/status online\|away` | Đổi trạng thái (gửi qua UDP ngay lập tức) |
| `/help` | Xem lệnh |
| `/quit` | Thoát (gửi `OFFLINE`) |

Ví dụ:
```
[*] Listening on TCP port 5000
[*] Broadcasting presence on UDP port 9999
> /list
1. Triet (192.168.1.12:5000) online
> /chat Triet
[*] Connected to Triet (192.168.1.12:5000)
> /send slides.pdf
[*] Sending slides.pdf (2.40 MB) ... 0%
[*] Sending slides.pdf (2.40 MB) ... 25%
[*] Sending slides.pdf (2.40 MB) ... 50%
[*] Sending slides.pdf (2.40 MB) ... 75%
[*] Sending slides.pdf (2.40 MB) ... 100% Done.
```

## Kiểm thử
Chạy toàn bộ unittest từ thư mục gốc (41 ca, không cần mạng thật, không ghi file vào `downloads/`):
```sh
python -m unittest discover -s tests -p "test_*.py" -v
```
Thử thủ công theo từng module:
```sh
python tests/tcp_echo.py server --port 6000                    # cửa sổ 1: máy chủ echo TCP (mốc 1)
python tests/tcp_echo.py client --host 127.0.0.1 --port 6000   # cửa sổ 2: gõ chữ, nhận lại đúng chữ
python src/discovery.py                   # thử riêng UDP discovery
python src/console_ui.py                  # thử riêng giao diện: gõ dở, chờ tin giả, gõ tiếp
```
Kiểm tra file: gửi file 5 MB và so SHA-256 hai đầu (`shasum -a 256 <file>` trên macOS/Linux, `Get-FileHash <file>` trên PowerShell); thử gửi file khoảng 200 MB và vẫn chat trong lúc gửi; thử file không tồn tại và file trùng tên (tên mới có hậu tố `_1`).

## Cấu trúc thư mục
```
src/         mã nguồn: main, discovery, chat, protocol, console_ui, file_transfer
tests/       unittest và chương trình thử TCP echo
downloads/   nơi lưu file nhận được
docs/        BaoCao.pdf/.docx (báo cáo), ảnh Wireshark, ảnh chạy thật trên macOS, lanchat_capture.pcapng
```
Khung bản tin và mô hình luồng được mô tả trong `docs/BaoCao.pdf`.

## Wireshark
Ảnh chụp cửa sổ Wireshark thật (macOS, Wireshark 5.0) khi chạy hai bản chương trình: `docs/wireshark_udp_broadcast.png` (bộ lọc `udp.port == 9999`) và `docs/wireshark_tcp_handshake.png` (bộ lọc `tcp.port == 5002`). File bắt gói tương ứng: `docs/lanchat_capture.pcapng`. Giải thích chi tiết ở mục 10 của báo cáo.

## Giới hạn đã biết
- Hai người trùng tên trên hai máy khác nhau sẽ bị gộp chung một cuộc chat (kết nối được quản lý theo tên).
- Không mã hóa, không tiếp tục (resume) file bị đứt.
- Đã chạy thật trên Linux và macOS (một máy, nhiều bản chạy); khi demo vẫn nên thử thêm trên hai máy thật cùng Wi-Fi.
