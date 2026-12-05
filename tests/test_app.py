import csv
import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from werkzeug.datastructures import FileStorage
from jinja2 import DictLoader

import cv2
import numpy as np
from app import create_app
from engine import FallEngine, FallSignal, Settings

HEADERS = {"X-Fall-App": "1"}


def make_video(path, count=24):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (160, 120))
    assert writer.isOpened(), "MP4 encoder unavailable"
    for index in range(count):
        writer.write(np.full((120, 160, 3), index * 3 % 256, dtype=np.uint8))
    writer.release()


class FakeDetector:
    name, device_name = "test-model", "TEST"

    def predict(self, frame):
        return [[20, 20, 100, 100, 0.8, 1]]


class SignalTests(unittest.TestCase):
    def test_requires_votes_and_merges_flicker(self):
        signal = FallSignal(Settings())
        for i in range(4):
            self.assertEqual(signal.update(0.8, i / 10), (False, False, False))
        self.assertEqual(signal.update(0.8, 0.4), (True, True, False))
        self.assertEqual(signal.update(0, 0.5), (True, False, False))
        self.assertEqual(signal.update(0.8, 0.6), (True, False, False))
        for i in range(7, 25):
            state = signal.update(0, i / 10)
        self.assertEqual(state, (False, False, False))
        for i in range(4):
            self.assertFalse(signal.update(0.9, 3 + i / 10)[1])
        self.assertTrue(signal.update(0.9, 3.4)[1])

    def test_isolated_spike_and_reset(self):
        signal = FallSignal(Settings())
        self.assertFalse(signal.update(0.9, 0)[0])
        for i in range(1, 16):
            self.assertFalse(signal.update(0, i / 10)[0])
        for i in range(4):
            signal.update(0.8, 2 + i / 10)
        signal.reset()
        self.assertEqual(signal.update(0.8, 3), (False, False, False))

    def test_settings_reject_untrusted_values(self):
        for data in [[], None, {"confidence": True}, {"confidence": float('nan')},
                     {"confidence": float('inf')}, {"confidence": 1}, {"min_hits": 0},
                     {"min_hits": 9}, {"min_hits": 5.0}, {"min_hits": True},
                     {"confidence": 10**400}, {"confidence": -(10**400)}]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                Settings.parse(data)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.video = self.root / "input.mp4"
        make_video(self.video)
        self.app = create_app(FakeDetector(), self.root)
        self.client = self.app.test_client()

    def tearDown(self):
        for job in self.app.extensions["fall_jobs"].values():
            job.stop()
            if job.thread.ident is not None:
                job.thread.join(10)
        self.temp.cleanup()

    def upload(self):
        return self.client.post('/api/upload', headers=HEADERS,
                                data={'video': (io.BytesIO(self.video.read_bytes()), 'test.mp4')})

    def test_template_updates_are_visible_without_restarting_the_server(self):
        loader = DictLoader({'index.html': 'previous page'})
        self.app.jinja_loader = loader
        self.assertEqual(self.client.get('/').get_data(as_text=True), 'previous page')
        loader.mapping['index.html'] = 'updated page'
        self.assertEqual(self.client.get('/').get_data(as_text=True), 'updated page')

    def test_upload_process_download_actual_files(self):
        source = self.upload().get_json()
        self.assertEqual(source['width'], 160)
        response = self.client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS)
        self.assertEqual(response.status_code, 202)
        job_id = response.get_json()['job_id']
        job = self.app.extensions['fall_jobs'][job_id]
        job.thread.join(10)
        state = self.client.get(f'/api/jobs/{job_id}').get_json()
        self.assertEqual(state['status'], 'finished', state)
        self.assertEqual(state['frame'], 24)
        self.assertEqual(state['event_count'], 1)
        self.assertFalse(state['alert'])
        response = self.client.get(f'/api/jobs/{job_id}/download/events')
        rows = list(csv.DictReader(io.StringIO(response.data.decode('utf-8-sig'))))
        response.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['end_reason'], 'source_end')
        self.assertEqual(float(rows[0]['start_seconds']), 0.4)
        response = self.client.get(f'/api/jobs/{job_id}/snapshot/1')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data.startswith(b'\xff\xd8'))
        response.close()
        cap = cv2.VideoCapture(str(job.directory / 'result.mp4'))
        self.assertTrue(cap.isOpened())
        self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), 24)
        cap.release()
        response = self.client.get(f'/api/jobs/{job_id}/stream')
        self.assertIn(b'Content-Type: image/jpeg', response.data)
        response.close()

    def test_rejects_invalid_files_and_api_values(self):
        for filename in ['file.exe', 'broken.mp4']:
            response = self.client.post('/api/upload', headers=HEADERS,
                                        data={'video': (io.BytesIO(b'not video'), filename)})
            self.assertEqual(response.status_code, 400)
        self.assertEqual(list((self.root / 'uploads').iterdir()), [])
        for body in [[], {'source_id': []}, {'source_id': 'x', 'settings': {'min_hits': True}}]:
            self.assertEqual(self.client.post('/api/jobs', json=body, headers=HEADERS).status_code, 400)
        for body in [{'kind': 'rtsp', 'url': 'file:///etc/passwd'},
                     {'kind': 'rtsp', 'url': 'rtsp://host:wrong'}, {'kind': 'webcam', 'index': True}]:
            self.assertEqual(self.client.post('/api/camera', json=body, headers=HEADERS).status_code, 400)
        self.assertEqual(self.client.get('/api/jobs/unknown').status_code, 404)

    def test_blocks_cross_site_and_remote_requests(self):
        self.assertEqual(self.client.post('/api/sample').status_code, 403)
        for headers in [dict(HEADERS, Origin='https://example.com'), dict(HEADERS, **{'Sec-Fetch-Site': 'cross-site'})]:
            self.assertEqual(self.client.post('/api/sample', headers=headers).status_code, 403)
        self.assertEqual(self.client.get('/api/health', base_url='http://evil.example').status_code, 403)
        self.assertEqual(self.client.get('/api/health', environ_base={'REMOTE_ADDR': '192.168.1.1'}).status_code, 403)

    def test_large_confidence_is_a_client_error(self):
        response = self.client.post('/api/jobs', headers=HEADERS,
                                    json={'source_id': 'unused', 'settings': {'confidence': 10**400}})
        self.assertEqual(response.status_code, 400)
        self.assertIn('error', response.get_json())

    def test_upload_disk_error_cleans_partial_file(self):
        def disk_full(upload, path):
            Path(path).write_bytes(b'partial upload')
            raise OSError('disk full')

        with patch.object(FileStorage, 'save', disk_full):
            response = self.upload()
        self.assertEqual(response.status_code, 507)
        self.assertIn('dung lượng', response.get_json()['error'])
        self.assertEqual(list((self.root / 'uploads').iterdir()), [])

    def test_upload_cleanup_failure_explains_where_the_partial_file_remains(self):
        def disk_full(upload, path):
            Path(path).write_bytes(b'partial upload')
            raise OSError('disk full')

        with patch.object(FileStorage, 'save', disk_full), patch.object(Path, 'unlink', side_effect=OSError('permission denied')):
            response = self.upload()
        self.assertEqual(response.status_code, 507)
        self.assertIn('uploads', response.get_json()['error'])
        self.assertEqual(len(list((self.root / 'uploads').iterdir())), 1)

    def test_failed_worker_start_does_not_block_the_next_session(self):
        source = self.upload().get_json()
        with patch('app.FallEngine.start', side_effect=RuntimeError('thread unavailable')):
            response = self.client.post('/api/jobs', headers=HEADERS, json={'source_id': source['source_id']})
        self.assertEqual(response.status_code, 503)
        failed = self.app.extensions['fall_jobs'][source['source_id']]
        self.assertEqual(failed.snapshot()['status'], 'error')
        self.assertIsNone(failed.thread.ident)
        source = self.upload().get_json()
        response = self.client.post('/api/jobs', headers=HEADERS, json={'source_id': source['source_id']})
        self.assertEqual(response.status_code, 202)
        job = self.app.extensions['fall_jobs'][source['source_id']]
        job.thread.join(10)
        self.assertEqual(job.snapshot()['status'], 'finished')

    def test_one_job_and_stop_finalize_files(self):
        entered, release = threading.Event(), threading.Event()

        class BlockingDetector(FakeDetector):
            def predict(self, frame):
                entered.set()
                release.wait(5)
                return super().predict(frame)

        app = create_app(BlockingDetector(), self.root / 'blocking')
        client = app.test_client()
        source = client.post('/api/upload', headers=HEADERS,
                             data={'video': (io.BytesIO(self.video.read_bytes()), 'test.mp4')}).get_json()
        response = client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS)
        job_id = response.get_json()['job_id']
        job = app.extensions['fall_jobs'][job_id]
        try:
            self.assertTrue(entered.wait(5))
            self.assertEqual(client.get('/api/health').get_json()['active_job_id'], job_id)
            self.assertEqual(client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS).status_code, 409)
            self.assertEqual(client.get(f'/api/jobs/{job_id}/download/video').status_code, 409)
            self.assertEqual(client.post(f'/api/jobs/{job_id}/stop', headers=HEADERS).status_code, 200)
        finally:
            release.set()
            job.stop()
            job.thread.join(10)
        self.assertEqual(job.snapshot()['status'], 'stopped')
        self.assertIsNone(client.get('/api/health').get_json()['active_job_id'])
        self.assertTrue((job.directory / 'summary.json').is_file())

    def test_failed_detector_closes_event_and_writer(self):
        class FailingDetector(FakeDetector):
            calls = 0

            def predict(self, frame):
                self.calls += 1
                if self.calls == 7:
                    raise RuntimeError('rtsp://user:secret@camera')
                return super().predict(frame)

        job = FallEngine('error-test', str(self.video), 'video', 'test', FailingDetector(), Settings(), self.root)
        job.start(); job.thread.join(10)
        self.assertEqual(job.snapshot()['status'], 'error')
        self.assertNotIn('secret', job.snapshot()['error'])
        with (job.directory / 'events.csv').open(encoding='utf-8-sig') as file:
            self.assertEqual(list(csv.DictReader(file))[0]['end_reason'], 'error')
        cap = cv2.VideoCapture(str(job.directory / 'result.mp4'))
        self.assertTrue(cap.isOpened())
        cap.release()

    def test_reconnection_clears_old_votes(self):
        class ReconnectingCapture:
            connected = True
            timestamp = 0
            count = 0

            def __init__(capture, source, kind, stop):
                capture.stop = stop
                capture.thread = threading.Thread(target=lambda: None)
                capture.thread.start()

            def read(capture, previous):
                capture.count += 1
                if capture.count > 8:
                    capture.stop.set()
                    return None
                return capture.count, np.zeros((120, 160, 3), dtype=np.uint8), time.monotonic(), (1 if capture.count <= 4 else 2)

        job = FallEngine('reconnect', 0, 'webcam', 'fake camera', FakeDetector(), Settings(), self.root)
        with patch('engine.LiveCapture', ReconnectingCapture):
            job.start(); job.thread.join(10)
        self.assertEqual(job.snapshot()['status'], 'stopped')
        self.assertEqual(job.snapshot()['event_count'], 0, 'Votes from two disconnected camera sessions must not combine')

    def test_alert_outline_scales_for_4k_video(self):
        job = FallEngine('annotation', str(self.video), 'video', 'test', FakeDetector(), Settings(), self.root)
        image = job._annotate(np.zeros((3840, 2160, 3), dtype=np.uint8), [], True)
        self.assertEqual(image[10, 10].tolist(), [80, 80, 245])


if __name__ == '__main__':
    unittest.main()
