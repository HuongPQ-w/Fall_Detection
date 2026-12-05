"""Local upload -> snapshot -> inference -> MJPEG/CSV workflow from PigCounterApp."""
import atexit
import base64
import os
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from flask import Flask, Response, jsonify, render_template, request, send_from_directory
from werkzeug.exceptions import HTTPException
from engine import Detector, FallEngine, Settings, TERMINAL, cv2, open_capture

BASE_DIR = Path(__file__).resolve().parent
ALLOWED_VIDEO = {".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm"}


def create_app(detector=None, data_dir=BASE_DIR):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024**3
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    root = Path(data_dir)
    uploads, outputs = root / "uploads", root / "outputs"
    uploads.mkdir(parents=True, exist_ok=True)
    outputs.mkdir(parents=True, exist_ok=True)
    detector = detector or Detector(BASE_DIR / "models" / "yolov8n_p5fall.pt")
    sources, jobs = {}, {}
    control = threading.Lock()
    app.extensions["fall_jobs"] = jobs

    @app.before_request
    def local_only():
        if request.remote_addr not in {"127.0.0.1", "::1", None}:
            return jsonify(error="Ứng dụng chỉ nhận kết nối trên máy này."), 403
        host = urlsplit("http://" + request.host).hostname
        if host not in {"127.0.0.1", "localhost", "::1"}:
            return jsonify(error="Host không hợp lệ."), 403
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                return jsonify(error="Yêu cầu phải đến từ chính ứng dụng."), 403
            if request.headers.get("Sec-Fetch-Site") == "cross-site" or request.headers.get("X-Fall-App") != "1":
                return jsonify(error="Yêu cầu phải được gửi từ ứng dụng cục bộ."), 403

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return jsonify(error="Video vượt quá giới hạn 2 GB." if exc.code == 413 else exc.description), exc.code

    @app.errorhandler(ValueError)
    def bad_input(exc):
        return jsonify(error=str(exc)), 400

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ValueError("Cần gửi một đối tượng JSON hợp lệ.")
        return data

    def register_source(source, kind, label, owned=False):
        cap = None
        try:
            cap = open_capture(source, kind)
            if not cap.isOpened():
                raise ValueError("Không mở được nguồn. Kiểm tra file, địa chỉ camera hoặc quyền truy cập webcam.")
            ok, frame = cap.read()
            if not ok or frame is None:
                raise ValueError("Nguồn không trả về khung hình đọc được.")
            ok, buffer = cv2.imencode(".jpg", frame)
            if not ok:
                raise ValueError("Không tạo được ảnh xem trước.")
            source_id = uuid.uuid4().hex
            with control:
                for key, value in list(sources.items()):
                    if key not in jobs:
                        if value["owned"]:
                            Path(value["source"]).unlink(missing_ok=True)
                        del sources[key]
                sources[source_id] = dict(source=source, kind=kind, label=label, owned=owned)
            return jsonify(source_id=source_id, label=label, source_type=kind,
                           width=frame.shape[1], height=frame.shape[0],
                           snapshot="data:image/jpeg;base64," + base64.b64encode(buffer).decode("ascii"))
        except (ValueError, cv2.error):
            if kind == "ipwebcam":
                raise ValueError("Không nhận được hình từ IP Webcam. Kiểm tra điện thoại và máy tính cùng Wi-Fi, đã bật Start server và đúng địa chỉ/đăng nhập.") from None
            raise
        finally:
            if cap is not None:
                cap.release()

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/health")
    def health():
        with control:
            active_job_id = next((job.id for job in jobs.values() if job.snapshot()["status"] not in TERMINAL), None)
        return jsonify(status="ok", model=detector.name, device=detector.device_name, active_job_id=active_job_id)

    @app.post("/api/upload")
    def upload():
        file = request.files.get("video")
        if not file or not file.filename:
            raise ValueError("Chưa chọn video.")
        ext = Path(file.filename).suffix.lower()
        if ext not in ALLOWED_VIDEO:
            raise ValueError("Định dạng video không được hỗ trợ.")
        path = uploads / (uuid.uuid4().hex + ext)
        try:
            file.save(path)
            return register_source(str(path), "video", Path(file.filename).name, owned=True)
        except (ValueError, cv2.error, OSError) as exc:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                return jsonify(error="Không dọn được file tải dở trong uploads. Kiểm tra dung lượng và quyền ghi rồi xóa file tải dở."), 507
            if isinstance(exc, OSError):
                return jsonify(error="Không lưu được video. Kiểm tra dung lượng trống và quyền ghi thư mục uploads."), 507
            raise ValueError("Không đọc được video. Hãy thử file MP4/H.264.")

    @app.post("/api/sample")
    def sample():
        return register_source(str(BASE_DIR / "samples" / "S_M_99.mp4"), "video", "Video mẫu · S_M_99.mp4")

    @app.post("/api/camera")
    def camera():
        data = body()
        kind = data.get("kind")
        if kind == "webcam":
            index = data.get("index", 0)
            if type(index) is not int or not 0 <= index <= 9:
                raise ValueError("Chỉ số webcam phải là số nguyên từ 0 đến 9.")
            return register_source(index, kind, f"Webcam {index}")
        url = data.get("url")
        if not isinstance(kind, str) or kind not in {"rtsp", "ipwebcam"} or not isinstance(url, str) or len(url) > 2048 or any(ord(char) < 32 for char in url):
            raise ValueError("Nguồn camera không hợp lệ.")
        url = url.strip()
        if kind == "ipwebcam" and url and "://" not in url:
            url = "http://" + url
        schemes = {"http", "https"} if kind == "ipwebcam" else {"rtsp", "rtsps"}
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in schemes or not parsed.hostname or parsed.port == 0 or parsed.fragment or any(char.isspace() for char in url):
                raise ValueError()
        except ValueError:
            if kind == "ipwebcam":
                raise ValueError("Nhập địa chỉ IP Webcam hợp lệ, ví dụ http://192.168.1.10:8080.") from None
            raise ValueError("Nhập địa chỉ rtsp:// hoặc rtsps:// hợp lệ.")
        if kind == "ipwebcam":
            if parsed.path in {"", "/"}:
                parsed = parsed._replace(path="/video")
            return register_source(parsed.geturl(), kind, "IP Webcam · điện thoại")
        return register_source(url, "rtsp", "Camera RTSP")

    @app.post("/api/jobs")
    def start():
        data = body()
        settings = Settings.parse(data.get("settings", {}))
        source_id = data.get("source_id")
        if not isinstance(source_id, str):
            raise ValueError("Chưa chọn nguồn video.")
        with control:
            if any(job.snapshot()["status"] not in TERMINAL for job in jobs.values()):
                return jsonify(error="Hãy dừng phiên hiện tại trước khi bắt đầu phiên khác."), 409
            if source_id not in sources:
                return jsonify(error="Nguồn đã hết hạn. Vui lòng chọn lại."), 404
            if source_id in jobs:
                return jsonify(error="Phiên này đã chạy. Chọn lại nguồn để chạy phiên mới."), 409
            source = sources[source_id]
            job = FallEngine(source_id, source["source"], source["kind"], source["label"], detector, settings, outputs)
            jobs[source_id] = job
            try:
                job.start()
            except (RuntimeError, OSError):
                error = "Không khởi động được phiên. Chọn lại nguồn rồi thử lại."
                with job.lock:
                    job.state.update(status="error", error=error)
                return jsonify(error=error), 503
        return jsonify(job_id=source_id), 202

    def find_job(job_id):
        job = jobs.get(job_id)
        if job is None:
            from flask import abort
            abort(404, description="Phiên không tồn tại hoặc server đã khởi động lại.")
        return job

    @app.get("/api/jobs/<job_id>")
    def status(job_id):
        return jsonify(find_job(job_id).snapshot())

    @app.post("/api/jobs/<job_id>/stop")
    def stop(job_id):
        find_job(job_id).stop()
        return jsonify(status="stopping")

    @app.get("/api/jobs/<job_id>/stream")
    def stream(job_id):
        job = find_job(job_id)

        def generate():
            previous = None
            while True:
                tick = time.monotonic()
                jpeg = job.get_jpeg()
                if jpeg is not None and jpeg is not previous:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                    previous = jpeg
                if job.snapshot()["status"] in TERMINAL:
                    jpeg = job.get_jpeg()
                    if jpeg is not None and jpeg != previous:
                        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"
                    break
                time.sleep(max(0, 1 / 30 - (time.monotonic() - tick)))
        return Response(generate(), mimetype="multipart/x-mixed-replace; boundary=frame")

    @app.get("/api/jobs/<job_id>/download/<kind>")
    def download(job_id, kind):
        job = find_job(job_id)
        name = {"video": "result.mp4", "frames": "frames.csv", "events": "events.csv", "summary": "summary.json"}.get(kind)
        if name is None:
            return jsonify(error="Loại file không hợp lệ."), 404
        state = job.snapshot()
        if not state["downloads"]:
            return jsonify(error=state["error"] or "Đợi phiên kết thúc để file được lưu hoàn chỉnh."), 409
        if kind == "video" and state["video_error"]:
            return jsonify(error=state["video_error"]), 409
        return send_from_directory(job.directory, name, as_attachment=True, download_name=f"fall_{job_id[:8]}_{name}")

    @app.get("/api/jobs/<job_id>/snapshot/<int:event_id>")
    def event_image(job_id, event_id):
        return send_from_directory(find_job(job_id).directory, f"event_{event_id:04d}.jpg")

    def stop_all():
        for job in list(jobs.values()):
            job.stop()
        for job in list(jobs.values()):
            if job.thread.ident is not None:
                job.thread.join(timeout=15)
    atexit.register(stop_all)
    return app


if __name__ == "__main__":
    from werkzeug.serving import make_server
    port = 5002
    application = create_app()
    server = make_server("127.0.0.1", port, application, threaded=True)
    print(f"Fall Monitor: http://127.0.0.1:{port}", flush=True)
    if os.environ.get("FALL_OPEN_BROWSER") == "1":
        import webbrowser
        threading.Timer(0.5, webbrowser.open, args=[f"http://127.0.0.1:{port}"]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
