import base64
import unittest
from test_native_bridge import NativeBridgeTests


class NativeImageProtocolTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = NativeBridgeTests.asyncSetUp
    asyncTearDown = NativeBridgeTests.asyncTearDown
    admit = NativeBridgeTests.admit
    event = NativeBridgeTests.event

    async def test_pending_image_admitted_before_bytes_and_bound_completion(self):
        self.server.image_enabled = True
        event, _ = await self.admit(kind='group', input_modality='image', image_pending=True,
                                  image_data='', image_mime='', image_error='', text='[图片]')
        self.assertFalse(event.image_future.done())
        ready = {'type': 'image_ready', 'session': self.connection.session, 'id': event.incoming_message_id,
                 'room': '123@chatroom', 'sender': event.sender_id, 'image_data': base64.b64encode(b'image').decode(),
                 'image_mime': 'image/png', 'image_error': ''}
        with self.assertRaises(ValueError):
            await self.server._frame(self.connection, {**ready, 'sender': 'wxid_other'})
        self.assertFalse(event.image_future.done())
        await self.server._frame(self.connection, ready)
        self.assertEqual(await event.image_future, (b'image', ''))
        self.assertEqual(self.connection.events[event.incoming_message_id].expires_at, self.now+420)

    async def test_disconnect_finishes_pending_image_without_hanging(self):
        self.server.image_enabled = True
        event, _ = await self.admit(kind='group', input_modality='image', image_pending=True,
                                  image_data='', image_mime='', image_error='', text='[图片]')
        await self.server._disconnect(self.connection)
        self.assertEqual(await event.image_future, (b'', 'image_disconnected'))

    async def test_disabled_images_rejected(self):
        with self.assertRaises(ValueError):
            await self.admit(kind='group', input_modality='image', image_data='', image_mime='',
                             image_error='image_download_failed', text='[图片]')

del NativeBridgeTests
