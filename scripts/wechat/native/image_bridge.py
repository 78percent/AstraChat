"""Nonblocking image ingress using the pinned native CDN download command."""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from pathlib import Path
import re
import stat
import tempfile
import time
from xml.etree import ElementTree

from plugins.astrbot_plugin_roleplay_gateway.vision import MAX_IMAGE_BYTES, validate_image_bytes
from scripts.wechat.native.bridge_core import BridgeError, native_event, VOICE_COMMITS
from scripts.wechat_native_transport import TransportError


@dataclass(frozen=True)
class ImageDownload:
    filekey: str = field(repr=False)
    aeskey: str = field(repr=False)
    image_type: int


def image_snapshot(raw, settings, session, now):
    """Validate account/room/member/message before reading image XML metadata."""
    if not settings.image_enabled or settings.upstream_commit not in VOICE_COMMITS:
        return None
    event = native_event(raw, settings, session, now, image=True)
    if event is None:
        return None
    xml, event['text'] = event['text'], '[图片]'
    metadata = None
    try:
        if re.search(r'<!\s*(DOCTYPE|ENTITY)\b', xml, re.IGNORECASE):
            raise ValueError
        root = ElementTree.fromstring(xml)
        images = list(root.iter('img'))
        if root.tag != 'msg' or len(images) != 1 or images[0] not in list(root):
            raise ValueError
        attrs = images[0].attrib
        if len(attrs) > 64:
            raise ValueError
        if attrs.get('cdnmidimgurl') or attrs.get('filekey'):
            key, aeskey, kind = attrs.get('cdnmidimgurl') or attrs.get('filekey'), attrs.get('aeskey'), 2
        elif attrs.get('cdnbigimgurl'):
            key, aeskey, kind = attrs['cdnbigimgurl'], attrs.get('aeskey'), 1
        else:
            key, aeskey, kind = attrs.get('cdnthumburl'), attrs.get('cdnthumbaeskey') or attrs.get('aeskey'), 3
        if (not isinstance(key, str) or not 1 <= len(key.encode('utf-8')) <= 1023
                or any(ord(char) < 32 or ord(char) == 127 for char in key)
                or any(char in key for char in (':', '\\')) or key.startswith(('/', '.'))
                or not isinstance(aeskey, str) or not re.fullmatch(r'(?:[A-Fa-f0-9]{32}|[A-Fa-f0-9]{64})', aeskey)):
            raise ValueError
        length_field = 'cdnthumblength' if kind == 3 else 'hdlength' if kind == 1 else 'length'
        if length_field in attrs and (not re.fullmatch(r'[0-9]{1,10}', attrs[length_field])
                                     or int(attrs[length_field]) > MAX_IMAGE_BYTES):
            raise ValueError
        metadata = ImageDownload(key, aeskey, kind)
    except (ValueError, ElementTree.ParseError):
        pass
    return event, metadata


class NativeOperations:
    """One bounded native scheduler lease for downloads and outgoing commands.

    Receive polling owns a separate handle and only takes the DLL receive_lock.
    It never acquires this queue; cleanup must drain it before unloading the DLL.
    """

    def __init__(self, capacity=8):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='wechat-native-operation')
        self.futures = set()
        self.capacity, self.closed = capacity, False

    def submit(self, function, *args):
        self.futures = {future for future in self.futures if not future.done()}
        if self.closed or len(self.futures) >= self.capacity:
            raise BridgeError('native_operation_capacity')
        future = self.executor.submit(function, *args)
        self.futures.add(future)
        return future

    def close(self, timeout=130):
        self.closed = True
        _, pending = wait(tuple(self.futures), timeout=timeout) if self.futures else ((), ())
        self.executor.shutdown(wait=False, cancel_futures=True)
        return not pending


class ImageBridge:
    """Immediate ingress plus correlated completion; polling never waits for CDN."""

    def __init__(self, core, transport, operations=None):
        self.core, self.transport = core, transport
        self.operations = operations if operations is not None else NativeOperations()
        self.inputs = {}
        self.counts = dict(received=0, ready=0, failed=0, duplicate=0)

    def observe(self, raw, now):
        snapshot = image_snapshot(raw, self.core.settings, self.core.session, now)
        if snapshot is None:
            return None
        event, metadata = snapshot
        # Claim before native acquisition so repeated delivery never repeats the download.
        if not self.core.journal.claim_event(self.core.settings, self.core.session, event):
            self.counts['duplicate'] += 1
            return None
        self.counts['received'] += 1
        event.update(image_pending=False, image_data='', image_mime='', image_error='image_metadata_invalid')
        if metadata is not None:
            try:
                if len(self.inputs) >= 4:
                    raise BridgeError('native_operation_capacity')
                future = self.operations.submit(self._acquire, dict(event), metadata, time.monotonic() + 20)
                self.inputs[event['id']] = (event, future)
                event.update(image_pending=True, image_error='')
            except BridgeError:
                event['image_error'] = 'image_queue_full'
                self.counts['failed'] += 1
        else:
            self.counts['failed'] += 1
        return event

    def poll(self):
        ready = []
        for mid, (event, future) in tuple(self.inputs.items()):
            if not future.done():
                continue
            del self.inputs[mid]
            result = future.result()  # Unknown native execution must reach the owner loop.
            if event['id'] in self.core.revoked_ids or not self.core.allows(event['room']):
                continue
            self.counts['failed' if result['image_error'] else 'ready'] += 1
            ready.append({'type': 'image_ready', **{key: result[key] for key in
                ('session', 'id', 'room', 'sender', 'image_data', 'image_mime', 'image_error')}})
        return ready

    def _acquire(self, event, metadata, queue_deadline):
        if time.monotonic() > queue_deadline:
            event['image_error'] = 'image_queue_expired'
            return event
        if metadata is not None:
            workspace = None
            try:
                # No XML value can select a local destination. The native helper requires
                # a new file and closes it before its completion report is returned.
                workspace = Path(tempfile.mkdtemp(prefix='astrachat-image-')).resolve()
                destination = workspace / 'image.bin'
                with self.core.dispatch_gate:
                    refresh = getattr(self.core, 'refresh_permissions', None)
                    if refresh is not None:
                        refresh()
                    if event['id'] in self.core.revoked_ids or not self.core.allows(event['room']):
                        event['image_error'] = 'image_permission_revoked'
                        return event
                    if self.transport.download_image(metadata, destination) is not True:
                        raise ValueError('image_download_failed')
                info = destination.lstat()
                if (not stat.S_ISREG(info.st_mode) or destination.resolve(strict=True) != destination
                        or not 0 < info.st_size <= MAX_IMAGE_BYTES):
                    raise ValueError('image_invalid')
                with destination.open('rb') as stream:
                    data = stream.read(MAX_IMAGE_BYTES + 1)
                mime = validate_image_bytes(data)
                event.update(image_data=base64.b64encode(data).decode('ascii'), image_mime=mime, image_error='')
            except TransportError:
                # Unknown remote task execution must reach the owner loop and prevent
                # DLL unload; do not turn it into an ordinary recoverable image failure.
                if self.transport.pending:
                    raise
                event['image_error'] = 'image_download_failed'
            except Exception as error:
                codes = {'vision_decoder_unavailable': 'image_decoder_unavailable',
                         'vision_image_invalid': 'image_invalid', 'vision_image_too_large': 'image_invalid',
                         'image_invalid': 'image_invalid', 'image_download_failed': 'image_download_failed'}
                event['image_error'] = codes.get(str(error), 'image_download_failed')
            finally:
                # An uncertain native task may still own/write this file. Preserve
                # its private workspace together with the DLL for manual recovery.
                if workspace is not None and not self.transport.pending:
                    try:
                        if workspace.resolve(strict=True) == workspace:
                            (workspace / 'image.bin').unlink(missing_ok=True)
                            workspace.rmdir()
                    except OSError:
                        pass
        return event
