"""Offline checks for prepared SD inputs and interrupted updater-only tasks."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from recovery_tool import write_transaction as tx
from recovery_tool.task_backend import Backend, _check_manifest_pin


class StockModelPins(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.job = self.root / "job"
        self.dat = self.root / "BODYDATA.DAT"
        self.dat.write_bytes(b"first")
        self.backend = Backend(transport_factory=lambda: self.fail("unexpected transport"))
        guard = patch.object(self.backend, "_stock_transport", side_effect=AssertionError("unexpected transport"))
        self.transport = guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(self.transport.assert_not_called)

    def prepare_dat(self, *, receipt=False):
        inputs = {"camera_model": "ILCE-7RM5", "dat": str(self.dat)}
        digest = tx.digest(self.dat)
        if receipt:
            path = self.root / "receipt.json"
            tx.durable_json(path, dict(schema="sd-card-prepare-v1", status="VERIFIED",
                                       source_sha256=digest, target_sha256=digest,
                                       source_bytes=5, target_bytes=5, readback_verified=True,
                                       selected_camera_model="ILCE-7RM5",
                                       volume_identity=dict(device_identifier="fixture", mount_point="/test")))
            inputs["sd_preparation_receipt"] = str(path)
        with patch("recovery_tool.task_backend.inspect_package",
                   return_value={"sha256": digest, "version": "4.00", "bytes": 5}):
            self.backend.prepare("stock_sd_recovery", inputs, self.job)
        return json.loads((self.job / "task.json").read_text())

    def stage(self, metadata, *, dat=False):
        original, target = self.root / "before", self.root / "after"
        original.write_bytes(b"A" * 512)
        target.write_bytes(b"B" * 512)
        tx.prepare(self.job / "updater-stage", kind="updater_restore", identity=[],
                   regions=[dict(name="nflasha1", original=original, target=target)],
                   input_files=[self.dat] if dat else [], metadata=metadata)

    def test_same_path_same_size_replacement_rejected_before_transport(self):
        self.prepare_dat(receipt=True)
        self.dat.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "prepared DAT"):
            self.backend.stock_plan(self.job)
        self.assertIn("prepared DAT", self.backend.reconcile(self.job)["summary"])
        self.assertFalse((self.job / "updater-stage").exists())

    def test_old_task_uses_original_package_even_without_receipt(self):
        task = self.prepare_dat()
        task.pop("prepared_dat_sha256")
        tx.durable_json(self.job / "task.json", task)
        self.dat.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "prepared DAT"):
            self.backend.stock_plan(self.job)

    def test_card_receipt_is_checked_before_updater_only_reuse(self):
        task = self.prepare_dat(receipt=True)
        self.stage({"camera_model": "ILCE-7RM5"}, dat=True)
        Path(task["sd_preparation_evidence"]["receipt_path"]).write_text("{}")
        result = self.backend.apply(self.job)
        self.assertEqual(result["status"], "NO_WRITE", result)
        self.assertIn("receipt changed", result["summary"])

    def test_older_mismatched_card_and_host_pins_cannot_resume(self):
        task = self.prepare_dat(receipt=True)
        task.pop("prepared_dat_sha256")
        self.dat.write_bytes(b"other")
        task["target_package"]["sha256"] = tx.digest(self.dat)
        task["plan_digest"] = tx.digest(self.dat)
        tx.durable_json(self.job / "task.json", task)
        with self.assertRaisesRegex(ValueError, "prepared card receipt"):
            self.backend.stock_plan(self.job)

    def test_missing_composite_index_never_creates_authorization(self):
        self.prepare_dat()
        tx.durable_json(self.job / "stock-composite-plan.json", {})
        with self.assertRaisesRegex(ValueError, "create a new stock task"):
            self.backend.stock_plan(self.job)
        self.assertFalse((self.job / "stock-authorization.json").exists())

    def test_stage_pinned_different_dat_even_if_original_is_restored(self):
        self.prepare_dat()
        self.dat.write_bytes(b"other")
        self.stage({"camera_model": "ILCE-7RM5"}, dat=True)
        self.dat.write_bytes(b"first")
        with self.assertRaisesRegex(ValueError, "pin the prepared DAT"):
            self.backend.stock_plan(self.job)

    def test_prepared_model_cannot_change_before_first_capture(self):
        task = self.prepare_dat()
        task["inputs"]["camera_model"] = "ILCE-7M4"
        tx.durable_json(self.job / "task.json", task)
        with self.assertRaisesRegex(ValueError, "model differs"):
            self.backend.stock_plan(self.job)

    def test_legacy_updater_only_model_pin_precedes_apply_and_reconcile(self):
        self.backend.prepare("stock_sd_recovery", {"sd_ready": True}, self.job)
        task = json.loads((self.job / "task.json").read_text())
        task.pop("prepared_camera_model")
        task.pop("prepared_dat_sha256")
        tx.durable_json(self.job / "task.json", task)
        self.stage({"camera_model": "ILCE-1"})
        with patch.object(tx, "apply") as apply:
            rejected = self.backend.apply(self.job)
            self.assertEqual(rejected["status"], "NO_WRITE", rejected)
            self.assertIn("stage camera model differs", rejected["summary"])
            self.assertIn("stage camera model differs", self.backend.reconcile(self.job)["summary"])
            apply.assert_not_called()
        self.assertFalse((self.job / "manifest.json").exists())

    def test_pre_registry_r5_proof_and_archived_m4_remain_scoped(self):
        self.stage({"source_proof": {"camera_model": "ILCE-7RM5"}})
        path = self.job / "updater-stage/manifest.json"
        task = {"kind": "stock_sd_recovery", "inputs": {"camera_model": "ILCE-7RM5"}}
        _check_manifest_pin(self.job, task)
        task["inputs"] = {}
        with self.assertRaisesRegex(ValueError, "model differs"):
            _check_manifest_pin(self.job, task)
        manifest = json.loads(path.read_text())
        manifest["metadata"] = {}
        tx.durable_json(path, manifest)
        _check_manifest_pin(self.job, task)
        task["inputs"]["camera_model"] = "ILCE-7RM5"
        with self.assertRaisesRegex(ValueError, "model differs"):
            _check_manifest_pin(self.job, task)
