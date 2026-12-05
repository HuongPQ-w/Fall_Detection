# Fall Monitor — App nhận diện người té ngã

App web chạy cục bộ, dùng Flask và MJPEG để giám sát nguồn hình ảnh và nhận diện té ngã với tên hiển thị **YOLOv8n P5Fall**. Suy luận AI **bắt buộc dùng GPU NVIDIA qua CUDA**, không có chế độ CPU hay tự chuyển về CPU khi lỗi GPU.

## Mở app trên Windows

Giải nén toàn bộ ZIP vào một thư mục, rồi mở thư mục `FallDetectionApp` để chạy `run.bat`. Không chạy trực tiếp bên trong ZIP.

1. Máy cần **GPU NVIDIA** và driver hỗ trợ **CUDA 13.0**; kiểm tra bằng `nvidia-smi`. Cài Python **3.10 trở lên** nếu chưa có; bật Add Python to PATH. Máy bàn giao dùng Python 3.13 và RTX 4060 Laptop 8 GB.
2. Bấm đúp **run.bat**. Lần đầu app tạo `.venv` và cài thư viện; cần Internet để cài, các lần suy luận sau chạy cục bộ.
3. Trình duyệt mở **http://127.0.0.1:5002** sau khi nạp và warm-up model. App chỉ sử dụng cổng **5002** trên máy chạy server.
4. Mặc định app mở tab **IP Webcam** để quay bằng điện thoại. Kết nối theo hướng dẫn bên dưới; hoặc chọn tab **Video** → **Thử với video mẫu** → **Bắt đầu nhận diện**.
5. Khi xong, tải video, CSV sự kiện, CSV từng khung. Nhấp **Xem ảnh xác nhận** để xem ảnh của đợt cảnh báo.
6. Với camera, bấm **Dừng phiên**, đợi lưu kết quả, rồi nhấn **Ctrl+C** trong cửa sổ server để thoát. Không cưỡng bức tắt cửa sổ trong lúc đang ghi video.

Installer tạo `.venv` **độc lập**, không dùng thư viện Python toàn máy, và chạy `pip check` cùng kiểm tra CUDA trước khi đánh dấu cài xong. Bộ cài ghim **PyTorch 2.14.1+cu130** và **TorchVision 0.29.1+cu130** từ [kho CUDA chính thức của PyTorch](https://pytorch.org/get-started/previous-versions/). `run.bat` tự phát hiện bản cũ và gọi cài lại khi nâng cấp; gói PyTorch Windows khoảng 2 GB. Thư viện và dữ liệu ngoài thư mục app không bị thay đổi. Thiếu GPU, driver hoặc cài nhầm PyTorch CPU sẽ làm app dừng kèm thông báo, không chạy CPU thay thế.

Model và tensor suy luận nằm trên `cuda:0`; giao diện hiển thị `CUDA · NVIDIA GeForce RTX 4060 Laptop GPU`. Flask, đọc luồng IP Webcam, vẽ box, mã hóa MJPEG/MP4 và ghi CSV vẫn dùng CPU. Đây là các tác vụ truyền và lưu hình, không phải nhánh suy luận CPU. Đường phát MJPEG hỗ trợ tối đa 30 FPS, phụ thuộc tốc độ nguồn và toàn bộ pipeline; chỉ số **Tốc độ suy luận** chỉ đo AI.

Ảnh xem MJPEG và video MP4 được giới hạn **cạnh dài tối đa 1280 px**, giữ tỷ lệ và không phóng lớn nguồn nhỏ, để tránh nghẽn mã hóa với nguồn 4K. Đầu vào AI và ảnh chụp cảnh báo `event_XXXX.jpg` vẫn giữ độ phân giải nguồn; thông số suy luận không đổi. Upload tự hủy nếu **60 giây không có tiến triển** và mở lại các nút thao tác; những lượt upload vẫn đang truyền dữ liệu có thể kéo dài hơn 60 giây. Lịch trang chủ tính ngày/tháng thực, chỉ để tham khảo và không tự đặt lịch chạy phiên.

Chạy thủ công trong PowerShell:

```powershell
.\install.bat
.\.venv\Scripts\python.exe app.py
```

Linux có GPU NVIDIA: chạy `bash run.sh`. Bản bắt buộc CUDA không hỗ trợ macOS. App dùng cố định cổng **5002**, không đọc biến môi trường `PORT`. Nếu cổng đang bận, đóng phiên Fall Monitor đang chạy trước khi mở lại. Webcam là camera gắn vào **máy chạy server**, không phải camera từ điện thoại/máy truy cập từ xa.

## Quay bằng điện thoại với IP Webcam

1. Trên **điện thoại Android**, cài [IP Webcam](https://play.google.com/store/apps/details?id=com.pas.webcam). Cho phép app dùng camera khi điện thoại yêu cầu.
2. Kết nối điện thoại và máy tính vào **cùng mạng Wi-Fi**. Trong IP Webcam, chọn camera sau và hướng camera thấy toàn thân người trong vùng quan sát. Có thể bắt đầu với 640×480 hoặc 1280×720 để giảm tải Wi-Fi và CPU.
3. Kéo xuống cuối IP Webcam, bấm **Start server**. Giữ app đang phát hình, ghi lại địa chỉ IPv4 hiển thị trên điện thoại, ví dụ `http://192.168.1.10:8080`.
4. Trên **máy tính**, mở Fall Monitor bằng `run.bat`, chọn **IP Webcam**, nhập đúng địa chỉ vừa thấy rồi bấm **Kết nối điện thoại** (hoặc Enter). App tự thêm `/video` nếu nhập địa chỉ gốc; cũng nhận dạng `192.168.1.10:8080` không có tiền tố. Có thể dán URL luồng HTTP/HTTPS đầy đủ nếu ứng dụng camera dùng đường dẫn khác.
5. Khi hiện ảnh xem trước, bấm **Bắt đầu nhận diện**. Hình điện thoại được xử lý trên máy tính, có cảnh báo, ảnh sự kiện và xuất video/CSV giống các nguồn camera khác.
6. Khi quay xong, bấm **Dừng phiên** trên máy tính, đợi lưu kết quả rồi mới dừng server trên điện thoại. Nếu Wi-Fi ngắt, app thử nối lại mỗi 2 giây; không cần tạo phiên mới khi điện thoại vẫn giữ nguyên IP/cổng.

Ví dụ trên chỉ minh họa: thay IP/cổng bằng địa chỉ **điện thoại của bạn**. Máy tính kéo luồng từ điện thoại; giao diện Fall Monitor mở trên máy tính tại `http://127.0.0.1:5002`. Không cần cài driver USB hoặc bật tính năng cloud để dùng luồng trong Wi-Fi. Cách thêm `/video` theo [hướng dẫn IP Webcam của MathWorks](https://www.mathworks.com/help/supportpkg/ipcamera/ug/acquire-images-from-an-ip-camera-android-app.html).

Nếu không nhận hình, mở `http://<IP-điện-thoại>:<cổng>/video` bằng trình duyệt trên máy tính để kiểm tra. Kiểm tra Start server còn chạy, cùng Wi-Fi và mạng không chặn các thiết bị nhìn thấy nhau (guest Wi-Fi thường tách thiết bị). Nếu đặt đăng nhập trong IP Webcam, dùng URL `http://user:password@<IP>:<cổng>/video`; ký tự đặc biệt trong tên/mật khẩu cần URL-encode. App không lưu URL này vào browser storage hay báo cáo và xóa ô nhập sau khi kết nối thành công. Với iPhone, cần ứng dụng phát MJPEG HTTP/HTTPS tương thích rồi nhập URL luồng đầy đủ; bản này chưa kiểm chứng ứng dụng iOS cụ thể.

## Model và quyết định cảnh báo

- App nạp `models/yolov8n_p5fall.pt` bằng **Ultralytics 8.4.208** và chạy thử suy luận trước khi mở server. Checkpoint mới được lưu bằng Ultralytics 8.4.138 và đã kiểm tra tương thích với bản runtime này.
- Weights được sao chép nguyên vẹn từ **`best_seed0.pt`**, giữ tên file `yolov8n_p5fall.pt` và tên hiển thị **YOLOv8n P5Fall**. Kiến trúc là YOLOv8n only-P5 với DropBlock, thay cho checkpoint YOLO26s trước đây. SHA-256 trong `verification.json` dùng để đối chiếu nội dung weights.
- Checkpoint tham chiếu `__main__.DropBlock2D`; app đăng ký lớp tương thích cho bộ nạp weights. Khi eval, lớp giữ nguyên đầu vào đúng như notebook gốc; gọi ở chế độ train sẽ báo lỗi. Không dùng app này để huấn luyện model.
- Checkpoint thuộc loại `detect` và có tên lớp `{0: '0', 1: '1'}`. App kiểm tra định dạng này và giữ quy ước hiện có, lớp `1` là té ngã.
- Suy luận dùng GPU `cuda:0`, giữ `imgsz=640`, `conf=0.05` và `iou=0.7`, không giảm kích thước đầu vào hay đổi sang FP16. Ngưỡng cảnh báo mặc định là `0.20` với **5 phiếu trong 8 khung** đã xử lý. Có thể đổi ngưỡng và số phiếu trước khi bắt đầu phiên.
- Khi đã cảnh báo, cần **1 giây không còn biểu quyết dương** để kết thúc đợt; giảm việc báo lặp khi confidence chập chờn. Video dùng thời gian nguồn; camera dùng thời gian thực.
- `Đợt cảnh báo` là sự kiện trên **toàn khung hình**, không phải số người té ngã. Không có tracking theo từng người. Nhiều người ngã cùng lúc có thể nằm trong một đợt.
- `Độ tin cậy` là điểm model, không phải xác suất đã được hiệu chuẩn. Không có ground truth nên chưa có precision/recall/F1 được kiểm chứng.
- Video file xử lý mọi khung nhanh theo khả năng máy. Camera lấy khung mới nhất, bỏ khung cũ khi xử lý chậm, tự thử kết nối lại mỗi 2 giây và xóa biểu quyết cũ khi mất nguồn. 5/8 là số khung xử lý, độ trễ thực phụ thuộc FPS.
- Thời gian sự kiện video lấy từ timestamp từng khung, hỗ trợ nguồn FPS biến thiên; chỉ dùng FPS dự phòng nếu backend không trả timestamp hợp lệ. Nếu nguồn công bố số khung nhưng không đọc đủ, phiên báo lỗi/chưa đầy đủ thay vì báo hoàn tất. Metadata nguồn sai cũng có thể gây cảnh báo này.
- Tuổi khung camera tính từ lúc chụp, bao gồm độ trễ suy luận. Giao diện kiểm tra độ cũ độc lập mỗi giây, hủy yêu cầu cập nhật sau 5 giây không phản hồi và tự thử kết nối lại.

## Kết quả và giới hạn

Mỗi phiên ghi vào `outputs/<job_id>/`:

- `result.mp4`: khung nhận diện + chữ FALL/NON-FALL. Không giữ âm thanh gốc. Codec mp4v; xem bằng trình phát MP4 trên máy nếu trình duyệt không hỗ trợ.
- `events.csv`: id, giây bắt đầu/kết thúc, confidence đỉnh, thời gian phát hiện UTC, tên ảnh và lý do kết thúc. Bắt đầu là lúc đủ xác nhận, **không phải** ước lượng thời điểm cơ thể bắt đầu ngã.
- `frames.csv`: chỉ số khung, thời gian nguồn, confidence ngã, số box nghi ngã, trạng thái cảnh báo và FPS suy luận (không phải FPS toàn pipeline).
- `event_XXXX.jpg`: ảnh tại thời điểm xác nhận; confidence đỉnh trong CSV có thể thuộc khung sau ảnh này.
- `last_frame.jpg`: khung hình cuối để mở lại phiên sau khi giải phóng ảnh xem trước khỏi RAM.
- `summary.json`: tổng kết, cấu hình và tối đa 100 sự kiện gần nhất; CSV lưu toàn bộ.

Video kết quả dùng tốc độ khung hình cố định: nguồn video dùng FPS do backend báo, camera dùng 25 FPS. Vì vậy video kết quả **không giữ chính xác nhịp thời gian của nguồn FPS biến thiên hoặc camera khi xử lý chậm**. CSV ghi thời gian nguồn để đối chiếu; cần recorder riêng nếu cần ghi hình bằng chứng với thời gian nguyên gốc. Khi camera đổi độ phân giải, các khung ghi được đưa về kích thước của file kết quả đầu phiên, có viền đệm để giữ tỷ lệ. Ảnh xem và video ghi có cạnh dài tối đa 1280 px; ảnh đưa vào model và ảnh cảnh báo giữ nguyên kích thước nguồn.

Trạng thái `saving` được giữ trong lúc đóng video/CSV, đọc lại các khung của MP4 và ghi `summary.json` qua file tạm rồi thay thế nguyên tử. `written_frames` là số khung gửi vào bộ ghi, `recorded_frames` là số khung đọc lại được từ MP4. Hai số này được đối chiếu để phát hiện mất khung khi ghi. Video đọc được đủ số khung đã gửi vẫn tải được nếu phiên kết thúc sớm do lỗi lưu ảnh. CSV và tổng kết đã lưu đi kèm thông báo kết quả một phần. Nếu không lưu được tổng kết, app báo lỗi và ẩn các nút tải.

Chỉ một phiên xử lý tại một thời điểm. Tải lại trang tự nối lại phiên đang chạy từ server, kể cả khi bộ nhớ trình duyệt bị chặn. App giữ ID trước khi gửi lệnh bắt đầu để tìm lại phiên khi mất phản hồi. Luồng hình bị lỗi sẽ được thử tải lại riêng và giao diện báo mất luồng hình đến khi nhận lại được ảnh. Khởi động lại server làm mất danh sách phiên trong RAM; file kết quả vẫn giữ trên đĩa, mở trực tiếp trong `outputs`. App không tự xóa kết quả cũ; cần chủ động quản lý dung lượng khi chạy camera lâu. Video đã upload của phiên đã chạy cũng được giữ trong `uploads`.

Ứng dụng chỉ bind loopback, kiểm tra Host/Origin và yêu cầu header riêng cho lệnh thay đổi trạng thái; không phải bản triển khai máy chủ mạng. Không lưu URL/mật khẩu RTSP hoặc IP Webcam vào browser storage, báo cáo hay CSV. Backend OpenCV có thể ghi chẩn đoán camera vào terminal; không chia sẻ log thô có thông tin riêng tư. Model `.pt` dùng pickle: chỉ thay weights bằng checkpoint bạn tin cậy.

Cảnh báo là hỗ trợ quan sát, cần con người kiểm tra. Chưa đánh giá camera thật, góc nhìn mới, thiếu sáng, nằm/ngồi chủ động hoặc che khuất. Chưa có gửi SMS/email hay liên hệ bên ngoài.

## Kiểm thử

Bộ kiểm thử gồm **36 test Python và 26 test JavaScript**. Ba ca GPU kiểm tra thiếu CUDA phải dừng trước khi nạp model, warm-up và suy luận đều chọn GPU 0, lỗi CUDA không được thử lại bằng CPU. Ca DropBlock kiểm tra eval giữ nguyên tensor đầu vào và chế độ train phải báo lỗi. Ca 4K kiểm tra giới hạn kích thước ảnh xem/MP4, tọa độ box và việc giữ nguyên đầu vào AI/ảnh cảnh báo. Các ca IP Webcam kiểm tra chuẩn hóa URL, từ chối địa chỉ sai, che thông tin đăng nhập khi lỗi và luồng **HTTP MJPEG trên localhost** qua các bước xem trước, ngắt, nối lại và lưu kết quả. Các ca này dùng server giả lập điện thoại. Các ca hồi quy kiểm tra dữ liệu cũ, nối lại MJPEG, mất phản hồi khi bắt đầu, lỗi bộ nhớ trình duyệt, lỗi tạo worker, lỗi upload, kết quả một phần, MP4 thiếu khung, lỗi lưu ảnh, điều hướng bàn phím trong hộp thoại và giải phóng JPEG sau khi kết thúc phiên. Các ca giao diện mới kiểm tra upload đứng, upload dài còn tiến triển, hủy/hoàn tất upload, lịch chuyển năm, năm nhuận và giữ focus khi chọn ngày, khôi phục ngưỡng chọn nhanh và tab nguồn đúng với phiên.

Các ca kiểm thử bổ sung tái hiện lỗi trước khi sửa: đổi độ phân giải, video hỏng giữa chừng, video FPS biến thiên, xử lý chậm, thiếu metadata, lưu báo cáo chậm/lỗi, API treo và khôi phục kết nối. Kiểm thử giao diện dùng Node.js chuẩn (chỉ cần Node khi chạy test, không cần để mở app).

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node --test tests/test_ui.js
.\.venv\Scripts\python.exe tests/smoke_model.py
.\.venv\Scripts\python.exe -m pip check
```

Unit/integration test dùng video tổng hợp, fixture FPS biến thiên 6 khung trong `tests/fixtures/variable_fps.mp4` và detector giả. Fixture được tạo từ ảnh màu bằng concat với thời lượng `[0.1, 0.1, 1.5, 0.1, 0.1]` giây rồi mã hóa H.264. Smoke test nạp **checkpoint hiện tại qua Flask**, xử lý toàn bộ video mẫu, đọc lại video và CSV rồi ghi kết quả vào `verification.json`. `samples/reference_log_seed0.csv` lưu kết quả lịch sử của model cũ. Video mẫu chưa có nhãn đối chứng để đánh giá độ chính xác.

## Phần tái sử dụng / phần thay đổi

| PigCounterApp | Fall Monitor |
|---|---|
| Flask routes, upload, preview, worker, MJPEG | Giữ mô hình tổ chức, rút gọn cho một phiên |
| best.pt nhận diện heo | yolov8n_p5fall.pt nhận diện té ngã |
| Geometry ROI, hai cổng, crossing, batch | FallSignal: bỏ phiếu nhiều khung + gom đợt cảnh báo |
| Bảng đếm heo theo lượt | Nhật ký đợt nghi ngã + ảnh xác nhận |
| Tải video, CSV lượt, CSV crossing | Tải video, CSV sự kiện, CSV khung hình |
| Xóa file cũ khi khởi động, taskkill theo port | Giữ kết quả cũ; kết thúc worker trước khi thoát bình thường |

API trả kết quả boxes bằng `model.predict`, theo [tài liệu chính thức Ultralytics](https://docs.ultralytics.com/modes/predict/). License của Ultralytics và weights cần được xem xét theo cách bạn phân phối app; bản bàn giao này không thay đổi license của các thành phần gốc.
