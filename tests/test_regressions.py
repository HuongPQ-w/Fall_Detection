"""Regressions reproduced during the full app review; no camera is opened."""
import csv
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from app import create_app
from engine import FallEngine, Settings, TERMINAL
from test_app import FakeDetector, HEADERS, make_video


class RegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.video = self.root / 'input.mp4'
        make_video(self.video)

    def tearDown(self):
        self.temp.cleanup()

    def test_4k_output_is_bounded_but_ai_and_event_snapshot_keep_source_resolution(self):
        source_shape = (2160, 3840, 3)
        seen_shapes = []

        class Detector:
            def predict(detector, frame):
                seen_shapes.append(frame.shape)
                return [[600, 900, 1200, 1800, 0.8, 1]]

        class Capture:
            connected, timestamp = True, 0

            def __init__(capture, source, kind, stop):
                capture.stop, capture.count = stop, 0
                capture.thread = threading.Thread(target=lambda: None)
                capture.thread.start()

            def read(capture, previous):
                capture.count += 1
                if capture.count > 1:
                    capture.stop.set()
                    return None
                return 1, np.zeros(source_shape, np.uint8), time.monotonic(), 1

        job = FallEngine('4k-output', 'fake', 'ipwebcam', 'test', Detector(), Settings(min_hits=1), self.root)
        with patch('engine.LiveCapture', Capture):
            job.start()
            job.thread.join(10)
        self.assertFalse(job.thread.is_alive())
        self.assertEqual(job.snapshot()['status'], 'stopped')
        self.assertEqual(seen_shapes, [source_shape])
        preview = cv2.imdecode(np.frombuffer(job.get_jpeg(), np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(preview.shape[:2], (720, 1280))
        self.assertGreater(int(preview[400, 200, 2]), 150, 'Box coordinates must scale with the preview')
        snapshot = cv2.imread(str(job.directory / 'event_0001.jpg'))
        self.assertEqual(snapshot.shape, source_shape)
        cap = cv2.VideoCapture(str(job.directory / 'result.mp4'))
        try:
            self.assertEqual((int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))), (1280, 720))
            self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), 1)
        finally:
            cap.release()

    def test_resolution_change_keeps_every_frame_and_aspect_ratio(self):
        class ChangingCapture:
            connected, timestamp = True, 0

            def __init__(capture, source, kind, stop):
                capture.stop, capture.count = stop, 0
                capture.thread = threading.Thread(target=lambda: None)
                capture.thread.start()

            def read(capture, previous):
                capture.count += 1
                if capture.count > 4:
                    capture.stop.set()
                    return None
                shape = (120, 160, 3) if capture.count == 1 else (160, 320, 3)
                frame = np.full(shape, (180, 0, 0), dtype=np.uint8)
                return capture.count, frame, time.monotonic(), (1 if capture.count == 1 else 2)

        job = FallEngine('resolution', 0, 'webcam', 'fake', FakeDetector(), Settings(), self.root)
        with patch('engine.LiveCapture', ChangingCapture):
            job.start()
            job.thread.join(10)
        self.assertFalse(job.thread.is_alive())
        self.assertEqual(job.snapshot()['status'], 'stopped')
        self.assertEqual(job.snapshot()['frame'], 4)
        cap = cv2.VideoCapture(str(job.directory / 'result.mp4'))
        decoded = []
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            decoded.append(frame)
        cap.release()
        self.assertEqual(len(decoded), 4)
        self.assertEqual(decoded[-1].shape[:2], (120, 160))
        self.assertLess(int(decoded[-1][2, 80].max()), 15, 'Wide image must be padded, not stretched')

    def test_corrupt_video_is_reported_incomplete(self):
        path = self.root / 'corrupt.mp4'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 10, (320, 240))
        self.assertTrue(writer.isOpened())
        for index in range(90):
            frame = np.full((240, 320, 3), index * 3 % 255, np.uint8)
            cv2.putText(frame, str(index), (25, 100), cv2.FONT_HERSHEY_SIMPLEX, 2, (255, 0, 0), 3)
            writer.write(frame)
        writer.release()
        data = bytearray(path.read_bytes())
        start, end = data.index(b'mdat') + 4, data.index(b'moov') - 4
        low, high = start + (end - start) // 3, start + (end - start) // 2
        data[low:high] = bytes(high - low)
        path.write_bytes(data)
        job = FallEngine('corrupt', str(path), 'video', 'fake', FakeDetector(), Settings(), self.root)
        job.start()
        job.thread.join(10)
        state = job.snapshot()
        self.assertGreater(state['frame'], 0)
        self.assertLess(state['frame'], state['total_frames'])
        self.assertEqual(state['status'], 'error')
        self.assertTrue(state['error'])
        with (job.directory / 'events.csv').open(encoding='utf-8-sig') as file:
            self.assertEqual(list(csv.DictReader(file))[-1]['end_reason'], 'error')

    def test_variable_fps_uses_frame_timestamps(self):
        source = Path(__file__).parent / 'fixtures' / 'variable_fps.mp4'
        cap = cv2.VideoCapture(str(source))
        timestamps = []
        while True:
            ok, _ = cap.read()
            if not ok:
                break
            timestamps.append(cap.get(cv2.CAP_PROP_POS_MSEC) / 1000)
        cap.release()
        self.assertEqual(len(timestamps), 6)
        job = FallEngine('vfr', str(source), 'video', 'fake', FakeDetector(), Settings(), self.root)
        job.start()
        job.thread.join(10)
        state = job.snapshot()
        self.assertEqual(state['status'], 'finished', state)
        self.assertAlmostEqual(state['events'][0]['start_seconds'], timestamps[4], places=3)

    def test_missing_timestamps_and_frame_count_have_fallbacks(self):
        cap = cv2.VideoCapture(str(self.video))

        class MissingMetadata:
            isOpened, read, release = cap.isOpened, cap.read, cap.release

            def get(capture, key):
                if key in {cv2.CAP_PROP_POS_MSEC, cv2.CAP_PROP_FRAME_COUNT}:
                    return float('nan')
                return cap.get(key)

        job = FallEngine('missing-metadata', str(self.video), 'video', 'fake', FakeDetector(), Settings(), self.root)
        with patch('engine.open_capture', return_value=MissingMetadata()):
            job.start()
            job.thread.join(10)
        state = job.snapshot()
        self.assertEqual(state['status'], 'finished', state)
        with (job.directory / 'frames.csv').open(encoding='utf-8-sig') as file:
            times = [float(row['seconds']) for row in csv.DictReader(file)]
        self.assertEqual(len(times), 24)
        self.assertEqual(times[0], 0)
        self.assertAlmostEqual(times[-1], 2.3)
        self.assertTrue(all(a < b for a, b in zip(times, times[1:])))

    def test_frame_age_includes_slow_inference(self):
        clock = {'seconds': 100.0}
        published, finish = threading.Event(), threading.Event()

        class SlowDetector(FakeDetector):
            def predict(detector, frame):
                clock['seconds'] += 10
                return []

        class Capture:
            connected, timestamp = True, 100.0

            def __init__(capture, source, kind, stop):
                capture.stop, capture.count = stop, 0
                capture.thread = threading.Thread(target=lambda: None)
                capture.thread.start()

            def read(capture, previous):
                capture.count += 1
                if capture.count == 1:
                    return 1, np.zeros((120, 160, 3), np.uint8), 100.0, 1
                published.set()
                finish.wait(5)
                capture.stop.set()
                return None

        job = FallEngine('latency', 0, 'webcam', 'fake', SlowDetector(), Settings(), self.root)
        with patch('engine.LiveCapture', Capture), \
             patch('engine.time.monotonic', lambda: clock['seconds']), \
             patch('engine.time.time', lambda: 1000 + clock['seconds']):
            job.start()
            try:
                self.assertTrue(published.wait(5))
                state = job.snapshot()
                self.assertEqual(state['status'], 'running')
                self.assertEqual(1000 + clock['seconds'] - state['last_frame_at'], 10)
            finally:
                finish.set()
                job.thread.join(10)

    def test_downloads_wait_for_atomic_summary_save(self):
        reached, release = threading.Event(), threading.Event()
        write_text = Path.write_text

        def delayed_report(path, *args, **kwargs):
            if path.name.startswith('summary.json'):
                reached.set()
                release.wait(5)
            return write_text(path, *args, **kwargs)

        app = create_app(FakeDetector(), self.root / 'api')
        client = app.test_client()
        source = client.post('/api/upload', headers=HEADERS,
                             data={'video': (io.BytesIO(self.video.read_bytes()), 'test.mp4')}).get_json()
        with patch.object(Path, 'write_text', delayed_report):
            response = client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS)
            job_id = response.get_json()['job_id']
            job = app.extensions['fall_jobs'][job_id]
            try:
                self.assertTrue(reached.wait(5))
                state = client.get(f'/api/jobs/{job_id}').get_json()
                self.assertNotIn(state['status'], TERMINAL)
                self.assertFalse(state['downloads'])
                self.assertFalse((job.directory / 'summary.json').exists())
                self.assertEqual(client.get(f'/api/jobs/{job_id}/download/summary').status_code, 409)
            finally:
                release.set()
                job.thread.join(10)
        state = job.snapshot()
        self.assertEqual(state['status'], 'finished')
        self.assertTrue(state['downloads'])
        response = client.get(f'/api/jobs/{job_id}/download/summary')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.data)['status'], 'finished')
        response.close()
        self.assertFalse((job.directory / 'summary.json.tmp').exists())
        self.assertIsNone(job.jpeg)
        self.assertTrue(job.get_jpeg().startswith(b'\xff\xd8'))

    def test_failed_summary_save_does_not_offer_incomplete_downloads(self):
        write_text = Path.write_text

        def failed_report(path, *args, **kwargs):
            if path.name.startswith('summary.json'):
                raise OSError('disk full')
            return write_text(path, *args, **kwargs)

        job = FallEngine('report-error', str(self.video), 'video', 'fake', FakeDetector(), Settings(), self.root)
        with patch.object(Path, 'write_text', failed_report):
            job.start()
            job.thread.join(10)
        state = job.snapshot()
        self.assertEqual(state['status'], 'error')
        self.assertTrue(state['error'])
        self.assertFalse(state['downloads'])

    def test_silent_video_short_write_is_reported_and_download_is_blocked(self):
        real_writer = cv2.VideoWriter
        for limit in (0, 1):
            with self.subTest(recorded_frames=limit):
                class ShortWriter:
                    def __init__(writer, *args):
                        writer.output = real_writer(*args)
                        writer.count = 0

                    def isOpened(writer):
                        return writer.output.isOpened()

                    def write(writer, frame):
                        if writer.count < limit:
                            writer.output.write(frame)
                        writer.count += 1

                    def release(writer):
                        writer.output.release()

                app = create_app(FakeDetector(), self.root / f'short-{limit}')
                client = app.test_client()
                source = client.post('/api/upload', headers=HEADERS,
                                     data={'video': (io.BytesIO(self.video.read_bytes()), 'test.mp4')}).get_json()
                with patch('engine.cv2.VideoWriter', ShortWriter):
                    response = client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS)
                    job = app.extensions['fall_jobs'][response.get_json()['job_id']]
                    job.thread.join(10)
                self.assertFalse(job.thread.is_alive())
                state = job.snapshot()
                self.assertEqual(state['status'], 'error', state)
                self.assertEqual(state['recorded_frames'], limit)
                self.assertTrue(state['video_error'])
                self.assertTrue(state['downloads'])
                self.assertEqual(client.get(f'/api/jobs/{job.id}/download/video').status_code, 409)
                for kind in ('frames', 'events', 'summary'):
                    response = client.get(f'/api/jobs/{job.id}/download/{kind}')
                    self.assertEqual(response.status_code, 200)
                    response.close()
                report = json.loads((job.directory / 'summary.json').read_text(encoding='utf-8'))
                self.assertEqual(report['status'], 'error')
                self.assertEqual(report['video_error'], state['video_error'])

    def test_failed_snapshot_does_not_count_a_missing_event(self):
        app = create_app(FakeDetector(), self.root / 'snapshot-api')
        client = app.test_client()
        cases = [(hits, failure) for hits in (1, 5) for failure in (False, cv2.error('image write failed'))]
        for hits, failure in cases:
            with self.subTest(hits=hits, failure=str(failure)):
                job = FallEngine(f'snapshot-{hits}-{type(failure).__name__}', str(self.video), 'video', 'test',
                                 FakeDetector(), Settings(min_hits=hits), self.root)
                with patch('engine.cv2.imwrite', side_effect=[failure]):
                    job.start()
                    job.thread.join(10)
                self.assertFalse(job.thread.is_alive())
                state = job.snapshot()
                self.assertEqual(state['status'], 'error')
                self.assertEqual(state['event_count'], 0)
                self.assertEqual(state['events'], [])
                self.assertEqual(state['frame'], hits - 1)
                self.assertEqual(state['written_frames'], hits)
                self.assertEqual(state['recorded_frames'], hits)
                self.assertIsNone(state['video_error'], 'Readable partial video must remain available after a JPEG failure')
                app.extensions['fall_jobs'][job.id] = job
                response = client.get(f'/api/jobs/{job.id}/download/video')
                self.assertEqual(response.status_code, 200)
                response.close()
                with (job.directory / 'events.csv').open(encoding='utf-8-sig') as file:
                    self.assertEqual(list(csv.DictReader(file)), [])

    def test_writer_release_failure_still_persists_error_report(self):
        real_writer = cv2.VideoWriter

        class FailingRelease:
            def __init__(writer, *args):
                writer.output = real_writer(*args)

            def isOpened(writer):
                return writer.output.isOpened()

            def write(writer, frame):
                writer.output.write(frame)

            def release(writer):
                writer.output.release()
                raise cv2.error('release failed')

        job = FallEngine('release-failure', str(self.video), 'video', 'test', FakeDetector(), Settings(), self.root)
        with patch('engine.cv2.VideoWriter', FailingRelease):
            job.start()
            job.thread.join(10)
        self.assertFalse(job.thread.is_alive())
        self.assertEqual(job.snapshot()['status'], 'error')
        self.assertTrue(job.snapshot()['video_error'])
        self.assertTrue((job.directory / 'summary.json').is_file())

    def test_completed_jobs_release_jpegs_and_can_reopen_the_final_frame(self):
        app = create_app(FakeDetector(), self.root / 'jpeg-history')
        client = app.test_client()
        for _ in range(3):
            source = client.post('/api/upload', headers=HEADERS,
                                 data={'video': (io.BytesIO(self.video.read_bytes()), 'test.mp4')}).get_json()
            response = client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS)
            job = app.extensions['fall_jobs'][response.get_json()['job_id']]
            job.thread.join(10)
            self.assertEqual(job.snapshot()['status'], 'finished')
        for job in app.extensions['fall_jobs'].values():
            self.assertTrue(job.jpeg is None, 'Terminal sessions must release their cached JPEG')
            jpeg = job.get_jpeg()
            self.assertTrue(jpeg.startswith(b'\xff\xd8'))
            self.assertIsNone(job.jpeg, 'Reopening the final frame must not retain it in RAM')
            self.assertIsNotNone(cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR))
            response = client.get(f'/api/jobs/{job.id}/stream')
            self.assertEqual(response.data.count(b'Content-Type: image/jpeg'), 1)
            response.close()

    def test_final_frame_save_failure_finishes_with_an_error_and_releases_memory(self):
        write_bytes = Path.write_bytes

        def failed_final_frame(path, *args, **kwargs):
            if path.name == 'last_frame.jpg.tmp':
                raise OSError('disk full')
            return write_bytes(path, *args, **kwargs)

        job = FallEngine('final-frame-error', str(self.video), 'video', 'test', FakeDetector(), Settings(), self.root)
        with patch.object(Path, 'write_bytes', failed_final_frame):
            job.start()
            job.thread.join(10)
        self.assertFalse(job.thread.is_alive())
        state = job.snapshot()
        self.assertEqual(state['status'], 'error')
        self.assertIn('khung hình cuối', state['error'])
        self.assertTrue(state['downloads'])
        self.assertIsNone(job.jpeg)
        self.assertIsNone(job.get_jpeg())
        self.assertEqual(state['recorded_frames'], 24)
        self.assertTrue((job.directory / 'summary.json').is_file())
