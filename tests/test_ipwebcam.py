"""IP Webcam HTTP/MJPEG input, using a local test stream instead of a phone."""
import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock, patch

import cv2
import numpy as np
from app import create_app
from test_app import FakeDetector, HEADERS


class IpWebcamTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(FakeDetector(), self.temp.name)
        self.client = self.app.test_client()

    def tearDown(self):
        for job in self.app.extensions['fall_jobs'].values():
            job.stop()
            job.thread.join(15)
        self.temp.cleanup()

    def test_normalizes_phone_address_and_keeps_explicit_stream(self):
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        cap = Mock()
        cap.isOpened.return_value = True
        cap.read.return_value = (True, frame)
        cases = {
            'http://192.168.1.10:8080': 'http://192.168.1.10:8080/video',
            '  192.168.1.10:8080/  ': 'http://192.168.1.10:8080/video',
            'https://phone.local:8080/?token=abc': 'https://phone.local:8080/video?token=abc',
            'http://user:secret@phone.local:8080/video': 'http://user:secret@phone.local:8080/video',
            'http://phone.local:8080/custom.mjpg?q=1': 'http://phone.local:8080/custom.mjpg?q=1',
        }
        with patch('app.open_capture', return_value=cap) as opened:
            for entered, expected in cases.items():
                with self.subTest(entered=entered):
                    response = self.client.post('/api/camera', json={'kind': 'ipwebcam', 'url': entered}, headers=HEADERS)
                    self.assertEqual(response.status_code, 200, response.get_json())
                    opened.assert_called_with(expected, 'ipwebcam')
                    cap.release.assert_called()
                    self.assertEqual(response.get_json()['source_type'], 'ipwebcam')
                    self.assertNotIn('secret', response.get_data(as_text=True))

    def test_rejects_invalid_phone_sources_before_opening(self):
        urls = ['', 'file:///tmp/video', 'rtsp://phone/video', 'http://', 'http://host:0',
                'http://host:invalid', 'http://host:70000', 'http://[broken', 'http://host/#fragment',
                'http://phone.local/video\r\nheader: bad', 'http://bad host/video', None, []]
        with patch('app.open_capture') as opened:
            for url in urls:
                with self.subTest(url=url):
                    response = self.client.post('/api/camera', json={'kind': 'ipwebcam', 'url': url}, headers=HEADERS)
                    self.assertEqual(response.status_code, 400, response.get_data(as_text=True))
            self.assertEqual(self.client.post('/api/camera', json={'kind': [], 'url': 'http://host'}, headers=HEADERS).status_code, 400)
            opened.assert_not_called()

    def test_failed_connection_has_actionable_error_without_credentials(self):
        for failure in [ValueError('http://user:secret@phone'), cv2.error('http://user:secret@phone')]:
            with self.subTest(failure=type(failure).__name__), patch('app.open_capture', side_effect=failure):
                response = self.client.post('/api/camera', json={'kind': 'ipwebcam', 'url': 'http://user:secret@phone:8080'}, headers=HEADERS)
                self.assertEqual(response.status_code, 400)
                self.assertIn('Start server', response.get_json()['error'])
                self.assertNotIn('secret', response.get_data(as_text=True))

    def test_http_mjpeg_preview_detection_reconnect_and_stop(self):
        ok, encoded = cv2.imencode('.jpg', np.full((120, 160, 3), (80, 100, 140), np.uint8))
        self.assertTrue(ok)
        jpeg = encoded.tobytes()
        end_stream = threading.Event()
        connections = []
        connection_lock = threading.Lock()

        class Phone(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(handler):
                if handler.path != '/video':
                    handler.send_error(404)
                    return
                with connection_lock:
                    connections.append(handler.path)
                handler.send_response(200)
                handler.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=phoneframe')
                handler.end_headers()
                # Close each connection to exercise LiveCapture's reconnect path.
                try:
                    for _ in range(35):
                        if end_stream.is_set():
                            break
                        handler.wfile.write(b'--phoneframe\r\nContent-Type: image/jpeg\r\nContent-Length: ' +
                                            str(len(jpeg)).encode() + b'\r\n\r\n' + jpeg + b'\r\n')
                        handler.wfile.flush()
                        end_stream.wait(0.04)
                except ConnectionError:
                    pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Phone)
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()
        job = None
        try:
            response = self.client.post('/api/camera', json={'kind': 'ipwebcam', 'url': f'http://127.0.0.1:{server.server_port}'}, headers=HEADERS)
            self.assertEqual(response.status_code, 200, response.get_json())
            source = response.get_json()
            self.assertEqual((source['width'], source['height']), (160, 120))
            self.assertTrue(source['snapshot'].startswith('data:image/jpeg;base64,'))
            response = self.client.post('/api/jobs', json={'source_id': source['source_id']}, headers=HEADERS)
            self.assertEqual(response.status_code, 202)
            job = self.app.extensions['fall_jobs'][response.get_json()['job_id']]
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                state = job.snapshot()
                with connection_lock:
                    connection_count = len(connections)
                if connection_count >= 3 and state['frame'] > 35 and state['event_count'] > 0:
                    break
                if state['status'] == 'error':
                    self.fail(str(state))
                time.sleep(0.05)
            self.assertGreaterEqual(connection_count, 3, 'Preview + initial stream + reconnected stream expected')
            self.assertGreater(state['frame'], 35)
            self.assertGreater(state['event_count'], 0)
            self.assertEqual(state['source_type'], 'ipwebcam')
            response = self.client.post(f'/api/jobs/{job.id}/stop', headers=HEADERS)
            self.assertEqual(response.status_code, 200)
            job.thread.join(12)
            self.assertFalse(job.thread.is_alive())
            state = job.snapshot()
            self.assertEqual(state['status'], 'stopped', state)
            self.assertTrue(state['downloads'])
            self.assertTrue(job.get_jpeg().startswith(b'\xff\xd8'))
            cap = cv2.VideoCapture(str(job.directory / 'result.mp4'))
            self.assertTrue(cap.isOpened())
            self.assertEqual(int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), state['frame'])
            cap.release()
            summary = json.loads((job.directory / 'summary.json').read_text(encoding='utf-8'))
            self.assertEqual(summary['source_type'], 'ipwebcam')
        finally:
            if job:
                job.stop()
                job.thread.join(12)
            end_stream.set()
            server.shutdown()
            server.server_close()
            server_thread.join(5)


if __name__ == '__main__':
    unittest.main()
