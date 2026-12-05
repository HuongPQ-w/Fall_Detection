"""Inference requires CUDA and never falls back to CPU."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import torch
from engine import Detector


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.weights = Path(self.temp.name) / 'model.pt'
        self.weights.touch()
        self.torch, self.ultralytics = Mock(), Mock()
        self.torch.nn = torch.nn
        main_alias = patch.object(sys.modules['__main__'], 'DropBlock2D', create=True)
        main_alias.start()
        self.addCleanup(main_alias.stop)
        self.torch.cuda.is_available.return_value = True
        self.torch.cuda.get_device_name.return_value = 'NVIDIA RTX 4060'
        self.model = self.ultralytics.YOLO.return_value
        self.model.task, self.model.names = 'detect', {0: '0', 1: '1'}
        result = Mock()
        result.boxes.data.cpu.return_value.numpy.return_value.tolist.return_value = []
        self.model.predict.return_value = [result]
        modules = patch.dict('sys.modules', torch=self.torch, ultralytics=self.ultralytics)
        modules.start()
        self.addCleanup(modules.stop)

    def test_missing_cuda_fails_before_loading_model(self):
        self.torch.cuda.is_available.return_value = False
        with self.assertRaisesRegex(RuntimeError, 'GPU NVIDIA'):
            Detector(self.weights)
        self.ultralytics.YOLO.assert_not_called()

    def test_warmup_and_predictions_use_gpu_zero(self):
        detector = Detector(self.weights)
        self.assertEqual(detector.device, 0)
        self.assertIn('NVIDIA RTX 4060', detector.device_name)
        self.model.to.assert_called_once_with('cuda:0')
        frame = np.zeros((120, 160, 3), dtype=np.uint8)
        self.assertEqual(detector.predict(frame), [])
        self.assertEqual(self.model.predict.call_count, 2)
        for call in self.model.predict.call_args_list:
            self.assertEqual(call.kwargs['device'], 0)
            self.assertEqual(call.kwargs['imgsz'], 640)

    def test_cuda_failure_is_propagated_without_cpu_retry(self):
        detector = Detector(self.weights)
        self.model.predict.reset_mock()
        self.model.predict.side_effect = RuntimeError('CUDA out of memory')
        with self.assertRaisesRegex(RuntimeError, 'CUDA out of memory'):
            detector.predict(np.zeros((120, 160, 3), dtype=np.uint8))
        self.model.predict.assert_called_once()
        self.assertEqual(self.model.predict.call_args.kwargs['device'], 0)

    def test_dropblock_matches_notebook_eval_and_rejects_training(self):
        Detector(self.weights)
        layer = sys.modules['__main__'].DropBlock2D().eval()
        frame = torch.randn(1, 3, 8, 8)
        self.assertIs(layer(frame), frame)
        layer.train()
        with self.assertRaisesRegex(RuntimeError, 'inference'):
            layer(frame)
