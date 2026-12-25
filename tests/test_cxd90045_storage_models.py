"""Registry coverage for the unified CXD90045 raw-eMMC storage path."""
import unittest

from recovery_tool import board_install, ram_payloads as ram, sd_models, transport
from recovery_tool.task_backend import Backend, _check_model_scope


class CXD90045StorageModelTests(unittest.TestCase):
  def test_all_registered_cxd90045_models_use_shared_storage_route(self):
      assert set(sd_models.VERIFIED_CXD90045_MODELS) == {
          'ILCE-7M3', 'ILCE-7RM3', 'ILCE-7RM4A'}
      assert set(sd_models.EXPERIMENTAL_STORAGE_MODELS) == {
          'ILCE-7RM4', 'ILCE-7RM3A', 'ILCE-6600', 'ILCE-6400A', 'ILCE-6400',
          'ILCE-6100A', 'ILCE-6100', 'ILCE-9M2', 'ILCE-9', 'ZV-1A', 'ZV-1'}
      assert len(sd_models.CXD90045_STORAGE_MODELS) == 14
      assert len(set(sd_models.CXD90045_STORAGE_IDS)) == 14
      assert 'ILCE-7C' not in sd_models.CXD90045_STORAGE_IDS
      assert 'ZV-E10' not in sd_models.CXD90045_STORAGE_IDS
      for model in sd_models.CXD90045_STORAGE_MODELS:
          assert model.id in sd_models.SUPPORTED_STORAGE_MODELS
          assert ram.uses_pair(model.id) is True
          assert ram.profile(model.id)['product'] == 'A7R3'
          assert ram.profile(model.id)['stage2_version'] == b'm3-stage2-raw-20261216'
          assert transport.fastboot_products(model.id) == ('A7R3',)
          assert transport.valid_region('nflashaB0', model.id)
          assert transport.valid_region('nflasha', model.id)
          assert not transport.valid_region('cp-nor', model.id)
          assert board_install.expected_pings(model.id) == (b'zve10_uart_pp 16',)
          assert board_install.default_uf2(model.id).name == 'bridge-pp16.uf2'
          _check_model_scope('full_backup', {'camera_model': model.id})
          _check_model_scope('scoped_restore', {'camera_model': model.id})
          assert Backend._m3_storage_task(
              {'kind': 'full_backup', 'inputs': {'camera_model': model.id}})
      # Guided SD resources remain a separate, smaller set.
      assert 'ILCE-9' not in sd_models.SUPPORTED_GUIDED_MODELS
      assert 'ILCE-7RM4A' not in sd_models.SUPPORTED_GUIDED_MODELS
