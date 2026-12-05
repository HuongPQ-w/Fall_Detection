"""Run fall detection on video and live camera frames."""
import csv
import json
import math
import os
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|fflags;nobuffer+discardcorrupt|timeout;5000000")
import cv2
import numpy as np

TERMINAL = {"finished", "stopped", "error"}


@dataclass(frozen=True)
class Settings:
    confidence: float = 0.20
    min_hits: int = 5
    window: int = 8
    release_seconds: float = 1.0

    @classmethod
    def parse(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Cấu hình phải là một đối tượng JSON.")
        confidence, hits = data.get("confidence", 0.20), data.get("min_hits", 5)
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)) or not 0.05 <= confidence <= 0.95:
            raise ValueError("Ngưỡng tin cậy phải từ 0.05 đến 0.95.")
        if type(hits) is not int or not 1 <= hits <= 8:
            raise ValueError("Số khung xác nhận phải là số nguyên từ 1 đến 8.")
        return cls(confidence=confidence, min_hits=hits)


class FallSignal:
    """Notebook's vote plus a quiet period to merge flickering alerts."""
    def __init__(self, settings):
        self.settings = settings
        self.history = deque(maxlen=settings.window)
        self.active = False
        self.last_vote = None

    def update(self, confidence, seconds):
        self.history.append(confidence >= self.settings.confidence)
        voted = sum(self.history) >= self.settings.min_hits
        before = self.active
        if voted:
            self.active, self.last_vote = True, seconds
        elif self.active and seconds - self.last_vote >= self.settings.release_seconds:
            self.active = False
        return self.active, self.active and not before, before and not self.active

    def reset(self):
        self.history.clear()
        self.active, self.last_vote = False, None


class Detector:
    def __init__(self, weights):
        os.environ.setdefault("ULTRALYTICS_SAFE_LOAD", "true")
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("Ứng dụng yêu cầu GPU NVIDIA và PyTorch bản CUDA. Cài lại thư viện theo README.md và kiểm tra driver NVIDIA; không hỗ trợ suy luận CPU.")

        class DropBlock2D(torch.nn.Module):
            def forward(self, x):
                if self.training:
                    raise RuntimeError("DropBlock chỉ dùng cho inference, không dùng để train.")
                return x

        # The training notebook saved __main__.DropBlock2D; its eval path is identity.
        setattr(sys.modules["__main__"], "DropBlock2D", DropBlock2D)
        torch.serialization.add_safe_globals([(DropBlock2D, "__main__.DropBlock2D")])
        from ultralytics import YOLO

        weights = Path(weights)
        if not weights.is_file():
            raise FileNotFoundError(f"Thiếu model: {weights.name}")
        self.model = YOLO(str(weights))
        if self.model.task != "detect" or self.model.names != {0: "0", 1: "1"}:
            raise ValueError(f"Model phải dùng detect với lớp 0 và 1: {self.model.names}")
        self.device = 0
        self.device_name = f"CUDA · {torch.cuda.get_device_name(self.device)}"
        self.model.to("cuda:0")
        self.name, self.lock = weights.name, threading.Lock()
        self.predict(np.zeros((480, 640, 3), dtype=np.uint8))

    def predict(self, frame):
        with self.lock:
            result = self.model.predict(frame, imgsz=640, conf=0.05, iou=0.7,
                                        device=self.device, verbose=False)[0]
            return result.boxes.data.cpu().numpy().tolist()


def open_capture(source, kind):
    if kind == "webcam":
        return cv2.VideoCapture(source, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY)
    return cv2.VideoCapture(str(source), cv2.CAP_FFMPEG, [
        cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 3000,
    ])


class LiveCapture:
    """Keep the latest camera frame, preventing a backlog during slow inference."""
    def __init__(self, source, kind, stop):
        self.source, self.kind, self.stop = source, kind, stop
        self.condition = threading.Condition()
        self.frame, self.sequence, self.timestamp, self.connected = None, 0, 0, False
        self.generation = 0
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        generation = 0
        while not self.stop.is_set():
            cap = None
            try:
                cap = open_capture(self.source, self.kind)
                generation += 1
                while not self.stop.is_set() and cap.isOpened():
                    ok, frame = cap.read()
                    if not ok:
                        break
                    with self.condition:
                        self.frame, self.timestamp = frame, time.monotonic()
                        self.generation = generation
                        self.sequence += 1
                        self.connected = True
                        self.condition.notify_all()
            except cv2.error:
                pass
            finally:
                if cap is not None:
                    cap.release()
                with self.condition:
                    self.connected = False
                    self.condition.notify_all()
            self.stop.wait(2)

    def read(self, previous):
        with self.condition:
            self.condition.wait_for(lambda: self.sequence != previous or self.stop.is_set(), timeout=0.5)
            if self.sequence == previous or self.stop.is_set():
                return None
            return self.sequence, self.frame.copy(), self.timestamp, self.generation


class FallEngine:
    def __init__(self, job_id, source, kind, label, detector, settings, output_dir):
        self.id, self.source, self.kind, self.label = job_id, source, kind, label
        self.detector, self.settings = detector, settings
        self.directory = Path(output_dir) / job_id
        self.directory.mkdir(parents=True, exist_ok=False)
        self.stop_event, self.lock = threading.Event(), threading.Lock()
        self.jpeg, self.current_event, self.total_events = None, None, 0
        self.events = deque(maxlen=100)  # CSV retains the full history.
        self.state = dict(status="starting", error=None, frame=0, total_frames=0,
                          seconds=0, fps=0, source_fps=0, fall_confidence=0,
                          fall_boxes=0, alert=False, votes=0, last_frame_at=None, downloads=False,
                          written_frames=0, recorded_frames=0, video_error=None)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        with self.lock:
            if self.state["status"] not in TERMINAL:
                self.state["status"] = "stopping"

    def snapshot(self):
        with self.lock:
            return dict(self.state, job_id=self.id, label=self.label, source_type=self.kind,
                        event_count=self.total_events, events=[dict(e) for e in reversed(self.events)],
                        settings=dict(confidence=self.settings.confidence, min_hits=self.settings.min_hits,
                                      window=self.settings.window))

    def get_jpeg(self):
        with self.lock:
            if self.jpeg is not None or self.state["status"] not in TERMINAL:
                return self.jpeg
        try:
            return (self.directory / "last_frame.jpg").read_bytes()
        except OSError:
            return None

    def _close_event(self, seconds, reason, event_writer, event_file):
        if self.current_event is None:
            return
        self.current_event.update(end_seconds=round(seconds, 3), end_reason=reason)
        event_writer.writerow(self.current_event)
        event_file.flush()
        self.current_event = None

    def _run(self):
        cap = live = writer = None
        signal = FallSignal(self.settings)
        started = time.monotonic()
        index, seconds, sequence, generation = 0, 0.0, 0, 0
        written_frames = 0
        final_status, error = "finished", None
        fields = ["id", "start_seconds", "end_seconds", "peak_confidence", "detected_at", "snapshot", "end_reason"]
        try:
            with (self.directory / "frames.csv").open("w", newline="", encoding="utf-8-sig") as frame_file, \
                 (self.directory / "events.csv").open("w", newline="", encoding="utf-8-sig") as event_file:
                frames = csv.writer(frame_file)
                frames.writerow(["frame", "seconds", "fall_confidence", "fall_boxes", "alert", "fps"])
                event_writer = csv.DictWriter(event_file, fieldnames=fields)
                event_writer.writeheader()
                source_fps, total = 25.0, 0
                if self.kind == "video":
                    cap = open_capture(self.source, self.kind)
                    if not cap.isOpened():
                        raise ValueError("Không mở được video.")
                    source_fps = cap.get(cv2.CAP_PROP_FPS)
                    if not math.isfinite(source_fps) or source_fps <= 0:
                        source_fps = 25.0
                    frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
                    total = max(0, int(frame_count)) if math.isfinite(frame_count) else 0
                else:
                    live = LiveCapture(self.source, self.kind, self.stop_event)
                with self.lock:
                    self.state.update(status="running", total_frames=total, source_fps=source_fps)
                try:
                    while not self.stop_event.is_set():
                        if live:
                            item = live.read(sequence)
                            if item is None:
                                if not live.connected or (live.timestamp and time.monotonic() - live.timestamp > 3):
                                    with self.lock:
                                        self._close_event(seconds, "connection_lost", event_writer, event_file)
                                        signal.reset()
                                        self.state.update(status="reconnecting", alert=False, fall_confidence=0, fall_boxes=0, votes=0)
                                continue
                            sequence, frame, captured_at, current_generation = item
                            if generation and generation != current_generation:
                                with self.lock:
                                    self._close_event(seconds, "connection_lost", event_writer, event_file)
                                    signal.reset()
                            generation = current_generation
                            seconds = captured_at - started
                            captured_wall = time.time() - (time.monotonic() - captured_at)
                        else:
                            ok, frame = cap.read()
                            if not ok:
                                if not index:
                                    raise ValueError("Video không có khung hình đọc được.")
                                if total and index < total:
                                    raise ValueError(f"Video chưa xử lý đầy đủ: đọc được {index}/{total} khung. File có thể hỏng hoặc metadata không chính xác.")
                                break
                            timestamp = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
                            if math.isfinite(timestamp) and timestamp >= 0 and (index == 0 or timestamp > seconds):
                                seconds = timestamp
                            else:
                                seconds = seconds + 1 / source_fps if index else 0.0
                            captured_wall = time.time()
                        tick = time.monotonic()
                        detections = self.detector.predict(frame)
                        confidence = max((d[4] for d in detections if int(d[5]) == 1), default=0.0)
                        fall_boxes = sum(int(d[5]) == 1 and d[4] >= self.settings.confidence for d in detections)
                        alert, began, ended = signal.update(confidence, seconds)
                        fps = 1 / max(time.monotonic() - tick, 1e-6)
                        image = self._annotate(frame, detections, alert, max_size=1280)
                        if writer is None:
                            h, w = image.shape[:2]
                            writer_size = (w - w % 2, h - h % 2)
                            # shortcut: live export uses 25 FPS; use a timestamped recorder for evidence-grade capture.
                            writer = cv2.VideoWriter(str(self.directory / "result.mp4"),
                                                     cv2.VideoWriter_fourcc(*"mp4v"), source_fps, writer_size)
                            if not writer.isOpened():
                                raise ValueError("Không tạo được video kết quả. Kiểm tra dung lượng/quyền ghi.")
                        recording = image
                        h, w = image.shape[:2]
                        out_w, out_h = writer_size
                        if (w, h) != writer_size:
                            scale = min(out_w / w, out_h / h)
                            width, height = max(1, round(w * scale)), max(1, round(h * scale))
                            recording = np.zeros((out_h, out_w, 3), dtype=np.uint8)
                            x, y = (out_w - width) // 2, (out_h - height) // 2
                            recording[y:y + height, x:x + width] = cv2.resize(image, (width, height))
                        writer.write(recording)
                        written_frames += 1
                        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 82])
                        if not ok:
                            raise ValueError("Không tạo được ảnh xem trước.")
                        with self.lock:
                            if began:
                                filename = f"event_{self.total_events + 1:04d}.jpg"
                                if not cv2.imwrite(str(self.directory / filename), self._annotate(frame, detections, alert)):
                                    raise ValueError("Không lưu được ảnh cảnh báo.")
                                self.total_events += 1
                                self.current_event = dict(id=self.total_events, start_seconds=round(seconds, 3),
                                                          end_seconds=None, peak_confidence=round(confidence, 4),
                                                          detected_at=datetime.now(timezone.utc).isoformat(),
                                                          snapshot=filename, end_reason=None)
                                self.events.append(self.current_event)
                            if self.current_event:
                                self.current_event["peak_confidence"] = max(self.current_event["peak_confidence"], round(confidence, 4))
                            if ended:
                                self._close_event(seconds, "quiet_period", event_writer, event_file)
                            self.jpeg = encoded.tobytes()
                            self.state.update(status="running", frame=index + 1, seconds=round(seconds, 3),
                                              fps=round(fps, 1), fall_confidence=round(confidence, 4),
                                              fall_boxes=fall_boxes, alert=alert, votes=sum(signal.history),
                                              last_frame_at=captured_wall)
                        frames.writerow([index, round(seconds, 3), round(confidence, 4), fall_boxes, int(alert), round(fps, 1)])
                        index += 1
                        if index % 30 == 0:
                            frame_file.flush()
                finally:
                    with self.lock:
                        reason = "stopped" if self.stop_event.is_set() else "source_end"
                        if sys.exc_info()[0] is not None:
                            reason = "error"
                        self._close_event(seconds, reason, event_writer, event_file)
            if self.stop_event.is_set():
                final_status = "stopped"
        except Exception as exc:
            final_status = "error"
            # Capture URLs may contain passwords: never return raw backend errors.
            error = str(exc) if isinstance(exc, ValueError) else "Xử lý thất bại. Kiểm tra GPU/CUDA, model, nguồn và dung lượng lưu trữ."
        finally:
            with self.lock:
                self.state.update(status="saving", error=error, alert=False)
            if cap is not None:
                try:
                    cap.release()
                except (cv2.error, OSError):
                    final_status = "error"
                    error = error or "Không đóng được nguồn video."
            if live:
                self.stop_event.set()
                live.thread.join(timeout=10)
            recorded_frames, video_error = 0, None
            recording = None
            try:
                if writer is not None:
                    writer.release()
                if written_frames:
                    recording = cv2.VideoCapture(str(self.directory / "result.mp4"))
                    while recording.grab():
                        recorded_frames += 1
                    if recorded_frames != written_frames:
                        video_error = f"Video kết quả có {recorded_frames}/{written_frames} khung đọc được. Kiểm tra dung lượng lưu trữ."
            except (cv2.error, OSError):
                video_error = "Không đóng hoặc kiểm tra được video kết quả. Kiểm tra dung lượng lưu trữ."
            finally:
                if recording is not None:
                    try:
                        recording.release()
                    except (cv2.error, OSError):
                        video_error = "Không đóng được bộ kiểm tra video kết quả."
            if video_error:
                final_status = "error"
                error = f"{error} {video_error}" if error else video_error
            try:
                if self.jpeg is not None:
                    temporary = self.directory / "last_frame.jpg.tmp"
                    temporary.write_bytes(self.jpeg)
                    temporary.replace(self.directory / "last_frame.jpg")
            except OSError:
                final_status = "error"
                error = error or "Không lưu được khung hình cuối. Kiểm tra dung lượng lưu trữ."
            with self.lock:
                self.state.update(written_frames=written_frames, recorded_frames=recorded_frames, video_error=video_error)
            report = self.snapshot()
            report.update(status=final_status, error=error, downloads=written_frames > 0 or report["frame"] > 0)
            saved = False
            try:
                temporary = self.directory / "summary.json.tmp"
                temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                temporary.replace(self.directory / "summary.json")
                saved = True
            except OSError:
                final_status, error = "error", "Không lưu được tổng kết. Kiểm tra dung lượng lưu trữ."
            with self.lock:
                self.state.update(status=final_status, error=error, downloads=saved and report["downloads"])
                self.jpeg = None

    def _annotate(self, frame, detections, alert, max_size=None):
        source_h, source_w = frame.shape[:2]
        if max_size is not None and max(source_h, source_w) > max_size:
            ratio = max_size / max(source_h, source_w)
            image = cv2.resize(frame, (max(2, round(source_w * ratio)), max(2, round(source_h * ratio))))
        else:
            image = frame.copy()
        h, w = image.shape[:2]
        scale_x, scale_y = w / source_w, h / source_h
        scale = max(1, h / 720, w / 1280)
        thickness = max(2, round(2 * scale))
        for x1, y1, x2, y2, confidence, cls in detections:
            if confidence < self.settings.confidence:
                continue
            color = (80, 80, 245) if int(cls) == 1 else (170, 200, 50)
            x1, y1, x2, y2 = map(int, (x1 * scale_x, y1 * scale_y, x2 * scale_x, y2 * scale_y))
            cv2.rectangle(image, (x1, y1), (x2, y2), color, thickness)
            label = "FALL" if int(cls) == 1 else "NON-FALL"
            cv2.putText(image, f"{label} {confidence:.0%}", (max(0, x1), max(round(24 * scale), y1 - round(8 * scale))),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65 * scale, color, thickness)
        if alert:
            cv2.rectangle(image, (0, 0), (w - 1, h - 1), (80, 80, 245), round(6 * scale))
            cv2.putText(image, "FALL ALERT - CHECK PERSON", (round(16 * scale), round(34 * scale)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.75 * scale, (80, 80, 245), thickness)
        return image
