"""NOR source self-consistency is required; catalog boot hashes select tools."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from recovery_tool import nor_resources as nr


class Files:
    def __init__(self, label='custom'):
        self.files = {name: (label + name).encode() for name in nr.q.P1_PINS}
        self.files['p1chksum'] = b'\n'.join(
            hashlib.md5(self.files[name]).hexdigest().encode() + b'  ./' + name.encode()
            for name in ('boot/initrd.img', 'boot/vmlinux.bin'))

    def read(self, name):
        return self.files[name]


def profile(files, versions):
    return {'files': {name: {'sha256': nr.q.sha(files.read(name))} for name in nr.q.P1_PINS},
            'versions': versions}


class NOREnvironmentAdmissionTests(unittest.TestCase):
    def test_known_tools_and_cp_overrides_remain_unchanged(self):
        # Real configured tool IDs are retained, including the two CP overrides.
        self.assertEqual(len(nr.UPDATERS), 3)
        for key, versions in zip(nr.UPDATERS, (['2.00', '2.01'], ['3.00'], ['3.01', '6.02'])):
            with self.subTest(versions=versions):
                boot = Files(key)
                catalog = {'profiles': {key: profile(boot, versions)}}
                with patch.object(nr, 'CATALOG', catalog):
                    info = nr.inspect_updater_environment(boot)
                    self.assertEqual(nr.select_updater(boot), key)
                self.assertEqual(info['boot_profile'], key)
                self.assertEqual(info['official_versions'], versions)
                self.assertEqual(info['tool_selection'], 'matched_profile')
        self.assertTrue(nr.UPDATERS['94dbf6d871c1d995']['cp/udtrcp.bin'])
        self.assertTrue(nr.UPDATERS['5034ae00f3ac8d15']['cp/udtrcp.bin'])
        self.assertEqual(nr.UPDATERS[nr.DEFAULT_UPDATER], {})

    def test_catalog_111_and_105_use_default_without_claiming_602(self):
        for version in ('1.11', '1.05'):
            with self.subTest(version=version):
                boot = Files(version)
                with patch.object(nr, 'CATALOG', {'profiles': {'old-profile': profile(boot, [version])}}):
                    info = nr.inspect_updater_environment(boot)
                    self.assertEqual(nr.select_updater(boot), nr.DEFAULT_UPDATER)
                self.assertEqual(info['boot_profile'], 'old-profile')
                self.assertEqual(info['official_versions'], [version])
                self.assertEqual(info['tool_selection'], 'default_fallback')

    def test_unknown_self_consistent_boot_uses_default(self):
        with patch.object(nr, 'CATALOG', {'profiles': {'known': profile(Files('known'), ['6.02'])}}):
            info = nr.inspect_updater_environment(Files('unrecognized'))
        self.assertIsNone(info['boot_profile'])
        self.assertEqual(info['official_versions'], [])
        self.assertEqual(info['updater_profile'], nr.DEFAULT_UPDATER)
        self.assertEqual(info['tool_selection'], 'default_fallback')

    def test_corrupt_checksum_still_fails(self):
        boot = Files()
        boot.files['boot/initrd.img'] += b'corruption'
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            nr.select_updater(boot)

    def test_missing_required_file_still_fails(self):
        for name in (*nr.q.P1_PINS, 'p1chksum'):
            with self.subTest(name=name):
                boot = Files()
                del boot.files[name]
                with self.assertRaises(KeyError):
                    nr.select_updater(boot)

    def test_inspect_profile_admits_111_with_honest_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1, p8 = Path(tmp) / 'p1', Path(tmp) / 'p8'
            p1.write_bytes(b'boot-fat'); p8.write_bytes(b'cp-fat')
            boot = Files('1.11')
            catalog = {'profiles': {'old111': profile(boot, ['1.11'])}}
            with patch.object(nr, 'CATALOG', catalog), \
                 patch.object(nr, 'Fat', side_effect=[boot, object()]), \
                 patch.object(nr, 'cp_components', return_value={'cpapp-b.bin': b'cpapp'}) as cp:
                info = nr.inspect_profile(p1, p8)
            cp.assert_called_once()
        self.assertTrue(info['supported'])
        self.assertEqual(info['official_versions'], ['1.11'])
        self.assertEqual(info['boot_profile'], 'old111')
        self.assertEqual(info['updater_profile'], nr.DEFAULT_UPDATER)
        self.assertEqual(info['tool_selection'], 'default_fallback')


if __name__ == '__main__':
    unittest.main()
