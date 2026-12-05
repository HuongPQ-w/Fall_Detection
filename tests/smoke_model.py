"""Run the supplied real checkpoint on every frame of the supplied sample."""
import csv
import hashlib
import json
import platform
import site
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import BASE_DIR, create_app
from engine import cv2


def main():
    with tempfile.TemporaryDirectory() as temp:
        app = create_app(data_dir=temp)
        client = app.test_client()
        health = client.get('/api/health').get_json()
        assert health['device'].startswith('CUDA'), health
        weights = BASE_DIR / 'models' / health['model']
        headers = {'X-Fall-App': '1'}
        tick = time.monotonic()
        source = client.post('/api/sample', headers=headers)
        assert source.status_code == 200, source.get_json()
        started = client.post('/api/jobs', headers=headers, json={'source_id': source.get_json()['source_id']})
        assert started.status_code == 202, started.get_json()
        job = app.extensions['fall_jobs'][started.get_json()['job_id']]
        job.thread.join(180)
        if job.thread.is_alive():
            job.stop(); job.thread.join(30)
            raise AssertionError('Inference exceeded smoke-test time budget')
        state = job.snapshot()
        assert state['status'] == 'finished', state
        report_state = json.loads((job.directory / 'summary.json').read_text(encoding='utf-8'))
        assert report_state['status'] == state['status'] and report_state['downloads']
        assert state['frame'] == state['total_frames'] > 0, state
        assert state['recorded_frames'] == state['written_frames'] == state['frame'] and state['video_error'] is None, state
        assert job.jpeg is None and job.get_jpeg().startswith(b'\xff\xd8')
        with (job.directory / 'frames.csv').open(encoding='utf-8-sig') as file:
            frames = list(csv.DictReader(file))
        with (job.directory / 'events.csv').open(encoding='utf-8-sig') as file:
            events = list(csv.DictReader(file))
        assert len(frames) == state['frame']
        assert len(events) == state['event_count']
        cap = cv2.VideoCapture(str(job.directory / 'result.mp4'))
        assert cap.isOpened() and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) == len(frames)
        cap.release()
        assert all((job.directory / event['snapshot']).is_file() for event in events)
        report = dict(python=platform.python_version(), device=health['device'], opencv_runtime=cv2.__version__,
                      environment_isolated=sys.prefix != sys.base_prefix and not site.ENABLE_USER_SITE,
                      packages={name: version(name) for name in ['ultralytics', 'torch', 'opencv-python', 'flask', 'numpy']},
                      model=weights.name, model_sha256=hashlib.sha256(weights.read_bytes()).hexdigest(), sample='S_M_99.mp4',
                      processed_frames=len(frames), written_frames=state['written_frames'], recorded_frames=state['recorded_frames'],
                      alert_frames=sum(int(row['alert']) for row in frames),
                      events=len(events), first_alert_seconds=float(events[0]['start_seconds']) if events else None,
                      peak_fall_confidence=max(float(row['fall_confidence']) for row in frames),
                      wall_seconds=round(time.monotonic() - tick, 2),
                      accuracy_evaluated=False, settings=state['settings'])
    (BASE_DIR / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
