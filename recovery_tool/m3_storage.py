"""M3 physical eMMC snapshots: double-verified chunks and delta restore.

P5 startup image is already inside the user area. No M4 decryption or CP NOR
rebuild applies. Each restore is new and reconciles current bytes with the target.
"""
from __future__ import annotations
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from .resumable_region_read import _durable_json, _hash_file
from .transport import FastbootError, USBReadError, DestinationIOError, FastbootIdentityError
from .sd_models import CXD90045_STORAGE_IDS

SCHEMA = 'camera-recovery-m3-raw-v1'
MODEL = 'ILCE-7M3'
REGIONS = ('nflashaB0', 'nflashaB1', 'nflasha')
BACKUP_CHUNK = 8 * 1024 * 1024
WRITE_CHUNK = 512 * 1024
RETRIES = 3


def emit(progress, stage, message, **fields):
    if progress:
        progress(dict(stage=stage, message=message, **fields))


def resolve_snapshot(path, camera_model=None):
    p = Path(path).expanduser().resolve()
    candidates = (p, p/'snapshot')
    allowed = ({camera_model} if camera_model else set(CXD90045_STORAGE_IDS))
    for folder in candidates:
        manifest = folder/'snapshot.json'
        if manifest.is_file():
            row = json.loads(manifest.read_text())
            if row.get('schema') == SCHEMA and row.get('camera_model') in allowed:
                return dict(path=str(folder), camera_model=row['camera_model'])
    return None


def _regular(folder, name):
    if Path(name).name != name:
        raise ValueError('M3 snapshot contains an invalid file name')
    p = folder/name
    if p.is_symlink() or not p.is_file():
        raise ValueError('M3 snapshot file missing or symbolic: '+name)
    return p


def validate_snapshot(path, progress=None, camera_model=None):
    resolved = resolve_snapshot(path, camera_model)
    if resolved is None:
        raise ValueError('Select an M3/A7R3 raw eMMC snapshot or its parent task folder')
    folder = Path(resolved['path'])
    row = json.loads((folder/'snapshot.json').read_text())
    if not row.get('complete') or set(row.get('regions', {})) != set(REGIONS):
        raise ValueError('M3 backup has not completed double-read verification')
    total = sum(r['size'] for r in row['regions'].values())
    verified = 0
    for name in REGIONS:
        region = row['regions'][name]
        if type(region.get('size')) is not int or region['size'] <= 0 or region['size'] % 512:
            raise ValueError('M3 snapshot has invalid region size')
        expected = 0
        for item in region['segments']:
            if item['offset'] != expected or not 0 < item['bytes'] <= BACKUP_CHUNK or item['bytes'] % 512:
                raise ValueError('M3 snapshot has invalid segment geometry')
            p = _regular(folder, item['file'])
            if p.stat().st_size != item['bytes'] or _hash_file(p) != item['sha256']:
                raise ValueError('M3 snapshot checksum differs: '+item['file'])
            expected += item['bytes']; verified += item['bytes']
            emit(progress, 'restore_local_verify', 'Verifying M3 backup files', bytes=verified, total=total)
        if expected != region['size']:
            raise ValueError('M3 snapshot region coverage is incomplete')
    return folder, row


class Session:
    def __init__(self, connect, progress):
        self.connect, self.progress, self.transport = connect, progress, None
        self.budget = RETRIES

    def close(self):
        if self.transport is not None:
            try:
                self.transport.close()
            finally:
                self.transport = None

    def get(self):
        if self.transport is None:
            try:
                self.transport = self.connect('M3 storage session')
            except (OSError, USBReadError, FastbootError) as exc:
                self.retry(exc)
        return self.transport

    def size(self, name):
        while True:
            try:
                return self.get().region_size(name)
            except (OSError, USBReadError, FastbootError) as exc:
                self.retry(exc)

    def retry(self, exc):
        while True:
            if (isinstance(exc, (DestinationIOError, FastbootIdentityError)) or
                    not isinstance(exc, (OSError, USBReadError, FastbootError)) or self.budget <= 0 or
                    (isinstance(exc, OSError) and exc.errno not in {None, 5, 6, 19, 32, 60, 110, 116})):
                raise exc
            self.budget -= 1
            emit(self.progress, 'm3_reconnect', 'Reconnecting M3 RAM Fastboot', remaining=self.budget, reason=str(exc))
            try:
                self.close()
            except (OSError, FastbootError) as cleanup:
                if getattr(cleanup, 'usb_cleanup_dispose_failed', False):
                    raise
            try:
                self.transport = self.connect('M3 storage USB interrupted; reconnect and reconcile')
                return
            except (OSError, USBReadError, FastbootError) as reconnect_error:
                exc = reconnect_error

    def progressed(self):
        self.budget = RETRIES

    def read(self, name, offset, size):
        while True:
            try:
                with tempfile.TemporaryDirectory(prefix='m3-read-') as tmp:
                    p = Path(tmp)/'read.bin'
                    self.get().read_region(name, p, offset=offset, length=size)
                    data = p.read_bytes()
                    if len(data) != size:
                        raise ValueError('M3 short storage read')
                    return data
            except (OSError, USBReadError, FastbootError) as exc:
                self.retry(exc)


def _save(path, data):
    with path.open('xb') as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())


def backup(snapshot_dir, connect, progress=None, camera_model="ILCE-7M3"):
    folder = Path(snapshot_dir).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest = folder/'snapshot.json'
    row = json.loads(manifest.read_text()) if manifest.exists() else dict(
        schema=SCHEMA, camera_model=camera_model, complete=False, raw=True,
        includes=['physical eMMC user area', 'boot0', 'boot1', 'P5 startup snapshot'],
        excluded=['RPMB', 'external controller flash'], regions={})
    if row.get('schema') != SCHEMA or row.get('camera_model') != camera_model:
        raise ValueError('Backup task belongs to another snapshot model or format')
    session = Session(connect, progress)
    try:
        sizes = {name:session.size(name) for name in REGIONS}
        if any(n <= 0 or n % 512 for n in sizes.values()):
            raise ValueError('M3 eMMC geometry invalid')
        total = sum(sizes.values());done = 0
        for name in REGIONS:
            region = row['regions'].setdefault(name, dict(size=sizes[name], segments=[]))
            if region['size'] != sizes[name]:
                raise ValueError('Live eMMC size differs from backup task')
            # Verified segments remain immutable. Only a pending first read is
            # compared again after reconnect or restart.
            offset = 0
            for item in region['segments']:
                p = _regular(folder, item['file'])
                if item['offset'] != offset or p.stat().st_size != item['bytes'] or _hash_file(p) != item['sha256']:
                    raise ValueError('M3 saved verified checkpoint changed')
                offset += item['bytes']; done += item['bytes']
            if offset > sizes[name]:
                raise ValueError('M3 checkpoint exceeds live region')
            while offset < sizes[name]:
                size = min(BACKUP_CHUNK, sizes[name]-offset)
                stem = f'{name}-{offset:08x}'
                first = folder/(stem+'.first')
                if first.is_symlink():
                    raise ValueError('M3 first-read path is symbolic')
                pending_valid = (first.is_file() and first.stat().st_size == size and
                                 region.get('pending') == dict(offset=offset, bytes=size, sha256=_hash_file(first)))
                if pending_valid:
                    a = first.read_bytes()
                else:
                    # A first read is not verified backup data. A crash before
                    # its receipt commit only requires restarting this pair.
                    if first.exists():
                        first.unlink()
                    region.pop('pending', None)
                    a = session.read(name, offset, size)
                    _save(first, a)
                    region['pending'] = dict(offset=offset, bytes=size, sha256=sha256(a).hexdigest())
                    _durable_json(manifest, row)
                emit(progress, 'backup_read', 'Reading M3 chunk a second time', region=name, offset=offset, bytes=done, total=total)
                b = session.read(name, offset, size)
                mismatches = 0
                while a != b:
                    mismatches += 1
                    if mismatches >= RETRIES:
                        raise ValueError('M3 chunk did not produce two matching reads')
                    a = b; b = session.read(name, offset, size)
                target = folder/(stem+'.bin')
                if target.is_symlink():
                    raise ValueError('M3 segment path is symbolic')
                if target.exists() and target.read_bytes() != b:
                    target.unlink()  # uncommitted segment; current A/B agree
                if not target.exists():
                    _save(target, b)
                region['segments'].append(dict(offset=offset, bytes=size, file=target.name, sha256=sha256(b).hexdigest()))
                region.pop('pending', None); _durable_json(manifest, row)
                first.unlink(); offset += size; done += size; session.progressed()
                emit(progress, 'backup_verified', 'M3 chunk double-read verified', region=name, bytes=done, total=total)
        row['complete'] = True;_durable_json(manifest, row)
        return dict(status='VERIFIED', camera_model=camera_model, snapshot=str(folder), bytes=total,
                    message='eMMC user area and both boot areas double-read verified')
    finally:
        session.close()


def restore(snapshot_dir, job_dir, connect, progress=None):
    folder, snapshot = validate_snapshot(snapshot_dir, progress)
    job = Path(job_dir).expanduser().resolve();job.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt_path = job/'m3-restore.json'
    camera_model = snapshot['camera_model']
    receipt = dict(schema='camera-recovery-m3-restore-v1', camera_model=camera_model,
                   snapshot=str(folder), status='INCOMPLETE', processed=0, verified=0, failed=0, inflight=None)
    _durable_json(receipt_path, receipt)
    session = Session(connect, progress)
    try:
        for name in REGIONS:
            if session.size(name) != snapshot['regions'][name]['size']:
                raise ValueError('M3 restore source size differs from live '+name)
        total = sum((s['bytes']+WRITE_CHUNK-1)//WRITE_CHUNK for r in snapshot['regions'].values() for s in r['segments'])
        # Physical user area first; boot0 last. Every fragment is reconciled
        # with the target again after an uncertain write.
        for name in ('nflasha', 'nflashaB1', 'nflashaB0'):
            for item in snapshot['regions'][name]['segments']:
                target = _regular(folder, item['file']).read_bytes()
                if len(target) != item['bytes'] or sha256(target).hexdigest() != item['sha256']:
                    raise ValueError('M3 restore source changed after validation')
                for pos in range(0, len(target), WRITE_CHUNK):
                    data = target[pos:pos+WRITE_CHUNK];offset=item['offset']+pos
                    attempts = 0
                    while True:
                        current = session.read(name, offset, len(data))
                        if current == data:
                            receipt['verified'] += 1;session.progressed();break
                        receipt['inflight'] = dict(region=name, offset=offset, bytes=len(data), target_sha256=sha256(data).hexdigest())
                        _durable_json(receipt_path, receipt)
                        try:
                            # Restore only differing contiguous sectors within
                            # this bounded fragment, preserving all equal data.
                            start = None
                            runs = []
                            for i in range(0, len(data)+512, 512):
                                changed = i < len(data) and current[i:i+512] != data[i:i+512]
                                if changed and start is None:
                                    start = i
                                elif not changed and start is not None:
                                    runs.append((start, i));start = None
                            for first, last in runs:
                                session.get().write_raw_fragment(name, offset+first, data[first:last])
                            actual = session.read(name, offset, len(data))
                            if actual == data:
                                receipt['verified'] += 1;session.progressed();break
                            attempts += 1
                            if attempts >= RETRIES:
                                receipt['failed'] += 1;break
                        except (OSError, USBReadError, FastbootError) as exc:
                            session.retry(exc)  # next iteration reads before any write
                    receipt['processed'] += 1;receipt['inflight'] = None;_durable_json(receipt_path, receipt)
                    emit(progress, 'restore_write', 'Restoring M3 raw eMMC', region=name,
                         processed=receipt['processed'], total=total, verified=receipt['verified'], failed=receipt['failed'])
        receipt['status'] = 'VERIFIED' if not receipt['failed'] else 'PARTIAL'
        _durable_json(receipt_path, receipt)
        return dict(status=receipt['status'], camera_model=camera_model, emmc_status=receipt['status'],
                    nor_status='NOT_REQUIRED', processed=receipt['processed'],
                    verified=receipt['verified'], failed=receipt['failed'],
                    message='M3 eMMC restore verified' if not receipt['failed'] else f"Restore completed with {receipt['failed']} fragments not restored")
    finally:
        session.close()
