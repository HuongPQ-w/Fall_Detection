# Fall Monitor — Ứng dụng nhận diện người té ngã

Ứng dụng web chạy cục bộ để giám sát hình ảnh và phát hiện té ngã bằng **YOLOv8n P5Fall** (model tự huấn luyện). Backend dùng Flask, truyền hình ảnh bằng MJPEG, suy luận AI chạy trên **GPU NVIDIA (CUDA)**.

> 📷 **Ảnh/GIF demo**: _(chèn ảnh chụp màn hình hoặc GIF vào đây, ví dụ `docs/demo.gif`)_

## Tính năng

- **4 nguồn đầu vào**: video upload (tối đa 2 GB), **IP Webcam** (điện thoại Android), camera RTSP, webcam gắn vào máy chạy server.
- **Cảnh báo bằng bỏ phiếu nhiều khung** (mặc định 5 phiếu trong 8 khung gần nhất) thay vì báo ngay khi một khung vượt ngưỡng, giúp giảm báo nhầm.
- **Gom đợt cảnh báo**: cần 1 giây không còn phiếu dương mới kết thúc đợt, tránh báo lặp khi confidence chập chờn.
- **Xuất kết quả**: video có vẽ box, CSV sự kiện, CSV từng khung, ảnh xác nhận từng đợt, `summary.json`.
- **Chịu lỗi nguồn camera**: tự nối lại mỗi 2 giây, bỏ khung cũ khi xử lý chậm, tải lại trang vẫn nối lại phiên đang chạy.
- **Chỉ chạy local**: chỉ bind `127.0.0.1`, kiểm tra Host/Origin, header riêng cho mọi lệnh thay đổi trạng thái, CSP chặt.

## Kiến trúc

```
Nguồn (video / IP Webcam / RTSP / webcam)
   → app.py     Flask: upload, đăng ký nguồn, API phiên, stream MJPEG, tải kết quả
   → engine.py  FallEngine (1 thread/phiên)
                  ├─ Detector    YOLO trên cuda:0
                  ├─ FallSignal  bỏ phiếu 5/8 + khoảng lặng 1 giây
                  └─ ghi result.mp4, frames.csv, events.csv, event_XXXX.jpg, summary.json
   → templates/index.html + static/js/app.js   giao diện, poll trạng thái 500 ms
```

| File | Vai trò |
|---|---|
| `engine.py` | Lõi AI: `Settings`, `FallSignal`, `Detector`, `LiveCapture`, `FallEngine` |
| `app.py` | Flask API và các lớp bảo mật local |
| `static/js/app.js` | Giao diện (JavaScript thuần, không framework) |
| `tests/` | Kiểm thử Python và JavaScript |
| `models/yolov8n_p5fall.pt` | Weights của model |
| `verification.json` | Báo cáo chạy thử trên video mẫu, kèm SHA-256 của weights |

## Model

- Kiến trúc **YOLOv8n only-P5** (chỉ giữ đầu Detect ở P5) với khối baseline và DropBlock; weights lấy từ `best_seed0.pt` của quá trình huấn luyện nhiều seed.
- Hai lớp: `0` (không ngã) và `1` (**té ngã**). App kiểm tra đúng định dạng này khi nạp model.
- Suy luận: `imgsz=640`, `conf=0.05`, `iou=0.7`, trên `cuda:0`, không dùng FP16.
- Checkpoint tham chiếu lớp `__main__.DropBlock2D` từ notebook huấn luyện. App đăng ký lại lớp này cho bộ nạp weights; ở chế độ eval lớp trả nguyên đầu vào, ở chế độ train sẽ báo lỗi. **Không dùng app này để huấn luyện.**
- **Không có chế độ CPU** và không tự chuyển sang CPU khi GPU lỗi. Thiếu CUDA thì app dừng kèm thông báo.

## Cách quyết định cảnh báo

1. Mỗi khung, model trả về các box; điểm của khung là **confidence cao nhất của các box lớp 1**.
2. Khung được tính **1 phiếu** nếu điểm ≥ ngưỡng (mặc định `0.20`).
3. Cửa sổ trượt **8 khung**; đủ **5 phiếu** thì bật cảnh báo.
4. Sau khi cảnh báo, cần **1 giây** không còn phiếu dương để kết thúc đợt.

Có thể đổi ngưỡng (5–95%) và số phiếu (1–8) trước khi bắt đầu phiên. Giảm ngưỡng/số phiếu thì nhạy hơn nhưng báo nhầm nhiều hơn.

## Yêu cầu hệ thống

- GPU **NVIDIA** và driver hỗ trợ **CUDA 13.0** (kiểm tra bằng `nvidia-smi`).
- Python **3.10+** (đã chạy thử với Python 3.13, RTX 4060 Laptop 8 GB).
- Cần Internet khi cài thư viện lần đầu (PyTorch CUDA khoảng 2 GB).
- Windows hoặc Linux. Không hỗ trợ macOS.

## Cài đặt và chạy

**Windows**

1. Giải nén vào một thư mục, mở thư mục `FallDetectionApp`.
2. Bấm đúp `run.bat`. Lần đầu app tạo `.venv` riêng và cài thư viện, sau đó mở trình duyệt tại **http://127.0.0.1:5002**.

**Linux (có GPU NVIDIA)**

```bash
bash run.sh
```

**Chạy thủ công**

```powershell
.\install.bat
.\.venv\Scripts\python.exe app.py
```

App dùng cố định cổng **5002**. Khi xong, bấm **Dừng phiên** trên web, đợi lưu kết quả rồi nhấn `Ctrl+C` trong cửa sổ server.

## Sử dụng

**Thử nhanh bằng video mẫu**: tab **Video** → **Thử với video mẫu** → **Bắt đầu nhận diện**.

**Dùng điện thoại với IP Webcam (Android)**

1. Cài [IP Webcam](https://play.google.com/store/apps/details?id=com.pas.webcam), cho phép dùng camera.
2. Điện thoại và máy tính cùng Wi-Fi. Bấm **Start server** trong IP Webcam và ghi lại địa chỉ, ví dụ `http://192.168.1.10:8080`.
3. Trên máy tính, chọn tab **IP Webcam**, nhập địa chỉ rồi bấm **Kết nối điện thoại**. App tự thêm `/video` nếu bạn nhập địa chỉ gốc.
4. Khi thấy ảnh xem trước, bấm **Bắt đầu nhận diện**.

Nếu không nhận hình: mở `http://<IP-điện-thoại>:<cổng>/video` bằng trình duyệt trên máy tính để kiểm tra, và chắc rằng mạng Wi-Fi không tách biệt các thiết bị (guest Wi-Fi thường chặn). Với IP Webcam có đặt mật khẩu, dùng `http://user:password@<IP>:<cổng>/video`.

## Kết quả đầu ra

Mỗi phiên ghi vào `outputs/<job_id>/`:

| File | Nội dung |
|---|---|
| `result.mp4` | Video có box và nhãn FALL / NON-FALL |
| `events.csv` | Mỗi đợt cảnh báo: thời điểm bắt đầu/kết thúc, confidence đỉnh, thời gian UTC, tên ảnh, lý do kết thúc |
| `frames.csv` | Từng khung: thời gian nguồn, confidence, số box nghi ngã, trạng thái cảnh báo, FPS suy luận |
| `event_XXXX.jpg` | Ảnh tại thời điểm xác nhận (giữ độ phân giải nguồn) |
| `last_frame.jpg`, `summary.json` | Khung cuối và tổng kết phiên |

Thời điểm bắt đầu đợt là lúc **đủ xác nhận**, không phải lúc cơ thể bắt đầu ngã. Ảnh xem và video xuất có cạnh dài tối đa 1280 px; ảnh đưa vào model và ảnh cảnh báo giữ nguyên độ phân giải nguồn.

## Kiểm thử

Gồm **36 test Python** và **26 test JavaScript** (dùng detector giả nên không cần GPU để chạy phần lớn test), cộng một smoke test chạy model thật.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --test tests/test_ui.js
.\.venv\Scripts\python.exe tests/smoke_model.py
```

Các tình huống được kiểm: thiếu CUDA phải dừng trước khi nạp model và không rơi về CPU, DropBlock ở eval/train, nguồn 4K, đổi độ phân giải giữa chừng, video hỏng hoặc FPS biến thiên, MJPEG ngắt rồi nối lại, upload đứng, lỗi lưu kết quả, khôi phục phiên khi tải lại trang.

Smoke test trên video mẫu (72 khung, xem `verification.json`): 1 đợt cảnh báo bắt đầu ở 1.917 giây, confidence đỉnh 0.81, xử lý trong khoảng 6 giây trên RTX 4060 Laptop.

## Giới hạn

- **Chưa đánh giá độ chính xác của ứng dụng.** Video mẫu không có nhãn nên chưa có precision/recall/F1 ở mức ứng dụng; kết quả trên chỉ là một video minh họa.
- **Chưa thử với camera thật.** IP Webcam mới được kiểm bằng server giả lập trên localhost. Chưa đánh giá góc nhìn mới, thiếu sáng, che khuất, hay người chủ động nằm/ngồi.
- Không có tracking theo từng người: một đợt cảnh báo là sự kiện trên toàn khung hình, không phải số người ngã.
- `Độ tin cậy` là điểm của model, không phải xác suất đã hiệu chuẩn.
- Chỉ dùng thông tin từng khung; chưa có mô hình chuỗi thời gian.
- Chưa có gửi SMS/email; chỉ cảnh báo trên màn hình và âm báo.
- Video kết quả dùng FPS cố định nên không giữ nhịp thời gian thật của nguồn FPS biến thiên hoặc camera chậm; dùng CSV để đối chiếu thời gian.
- Chỉ xử lý một phiên tại một thời điểm. Khởi động lại server làm mất danh sách phiên trong RAM (file kết quả vẫn nằm trong `outputs/`).
- Cảnh báo chỉ mang tính hỗ trợ quan sát, cần con người kiểm tra.

## Bảo mật

- Chỉ bind `127.0.0.1`; không phải bản triển khai máy chủ mạng.
- Kiểm tra `Host`/`Origin` và yêu cầu header `X-Fall-App` cho các lệnh POST (chống CSRF).
- URL camera/mật khẩu không được lưu vào browser storage, báo cáo hay CSV; lỗi trả về được che thông tin đăng nhập.
- Model `.pt` dùng pickle: **chỉ thay weights bằng checkpoint bạn tin cậy.**

## Nguồn gốc dự án

Khung ứng dụng (Flask, upload, xem trước, worker, MJPEG) được tái sử dụng từ một dự án đếm heo trước đó của tác giả. Phần thay đổi chính: thay model nhận diện, bỏ ROI/crossing, thêm `FallSignal` (bỏ phiếu nhiều khung và gom đợt cảnh báo), thêm xuất CSV sự kiện/khung hình.

## Ghi công và giấy phép

- Phát hiện đối tượng: [Ultralytics YOLOv8](https://github.com/ultralytics/ultralytics). Thư viện này dùng giấy phép AGPL-3.0; hãy xem điều khoản khi bạn phân phối ứng dụng.
- Video mẫu `samples/S_M_99.mp4`: _(ghi nguồn/dataset và giấy phép ở đây)_
- Dataset huấn luyện: _(ghi tên dataset, ví dụ Roboflow Fall Detection, URFD, kèm link)_
- Ảnh giao diện và font: _(ghi nguồn và giấy phép)_
- Mã nguồn của dự án: _(chọn giấy phép, ví dụ MIT, rồi thêm file `LICENSE`)_

## Tác giả

Phạm Quỳnh Hương — sinh viên Trí tuệ nhân tạo, FPT University Cần Thơ.
GitHub: [HuongPQ-w](https://github.com/HuongPQ-w)
