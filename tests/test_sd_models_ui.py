"""Read-only worker capability metadata used by both desktop SD frontends."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from recovery_tool import task_worker
from recovery_tool.sd_models import guided_models, SUPPORTED_GUIDED_MODELS


class GuidedModelMetadataTests(unittest.TestCase):
    def test_metadata_requires_no_backend_or_camera_and_matches_registry(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(task_worker, 'Backend', side_effect=AssertionError('Backend must not open')):
            task_worker.handle({'action': 'sd_models'})
        messages = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(messages, [{'type': 'result', 'result': {'models': guided_models()}}])
        self.assertEqual({x['id'] for x in messages[0]['result']['models']}, set(SUPPORTED_GUIDED_MODELS))
        self.assertNotIn('ZV-E10', SUPPORTED_GUIDED_MODELS)

    def test_metadata_preserves_existing_validation_status_and_fx6_slot(self):
        rows = {x['id']: x for x in guided_models()}
        self.assertEqual({k for k, v in rows.items() if v['hardware_tested']}, {'ILCE-7M4', 'ILCE-7RM5', 'ILCE-7M3'})
        self.assertEqual(rows['ILME-FX6']['card_slot'], 'B')
        self.assertEqual(rows['ILCE-7M3']['platform'], 'arm32')
        self.assertEqual(rows['ILCE-7M3']['recovery_transport'], 'usb')
        self.assertIsNone(rows['ILCE-7M3']['card_slot'])
