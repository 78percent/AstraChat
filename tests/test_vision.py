"""Real image validation and fake-only OpenAI multimodal request contracts."""
import asyncio
import base64
from types import SimpleNamespace
import unittest

from plugins.astrbot_plugin_roleplay_gateway.vision import (
    ImageAttachment, ImageSource, VisionAdapter, VisionSettings, validate_image_bytes,
)


PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC')


def source(message='123', sender='wxid_alice', session='wechat:group:123@chatroom'):
    return ImageSource('wechat', session, message, sender)


class FakeProvider:
    def __init__(self, response='图1为白色小图。', error=None):
        self.calls, self.closed = [], False
        self.response, self.error = response, error
        self.provider_config = {'id': 'kouri-chat', 'type': 'openai_chat_completion',
                                'provider': 'custom', 'custom_extra_body': {}}
        self.client = SimpleNamespace(base_url='https://api.kouri.chat/v1',
            _client=SimpleNamespace(follow_redirects=False), close=self.close,
            chat=SimpleNamespace(completions=SimpleNamespace(create=self.create)))

    def get_model(self):
        return 'candidate-vision-model'

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',
            message=SimpleNamespace(content=self.response, refusal=None))])

    async def close(self):
        self.closed = True


class VisionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.provider = FakeProvider()
        self.models = []
        def factory(model):
            self.models.append(model)
            return self.provider
        self.factory = factory
        self.image = ImageAttachment(source(), PNG)

    def adapter(self, **kwargs):
        return VisionAdapter(self.factory, VisionSettings(True, 'candidate-vision-model'), **kwargs)

    async def test_disabled_never_reads_image_or_constructs_provider(self):
        result = await VisionAdapter(self.factory, VisionSettings()).describe((self.image,), '看图')
        self.assertEqual(result.text, '')
        self.assertEqual(self.models, [])
        self.assertEqual(result.failures[0].reason, 'vision_disabled')

    async def test_multiple_images_and_question_use_one_multimodal_request(self):
        second = ImageAttachment(source('124', 'wxid_bob'), PNG)
        result = await self.adapter().describe((self.image, second), '比较这两张')
        self.assertEqual(result.sources, (source(), source('124', 'wxid_bob')))
        self.assertEqual(result.text, '图1为白色小图。')
        self.assertEqual(result.failures, ())
        self.assertEqual(self.models, ['candidate-vision-model'])
        request = self.provider.calls[0]
        self.assertEqual(request['model'], 'candidate-vision-model')
        self.assertFalse(request['stream'])
        blocks = request['messages'][1]['content']
        self.assertIn('比较这两张', blocks[0]['text'])
        self.assertIn('wxid_alice', blocks[1]['text'])
        self.assertIn('124', blocks[3]['text'])
        self.assertEqual([part['image_url']['url'] for part in blocks if part['type'] == 'image_url'],
                         ['data:image/png;base64,' + base64.b64encode(PNG).decode()] * 2)
        self.assertTrue(self.provider.closed)

    async def test_invalid_images_are_reported_without_inventing_descriptions(self):
        invalid = ImageAttachment(source('124'), b'\x89PNG\r\n\x1a\nnot-a-decodable-image')
        result = await self.adapter().describe((invalid,), '看看')
        self.assertEqual(result.text, '')
        self.assertEqual(result.failures[0].source, source('124'))
        self.assertEqual(result.failures[0].reason, 'vision_image_invalid')
        self.assertEqual(self.models, [])

    async def test_per_image_and_batch_limits_report_every_unprocessed_source(self):
        images = tuple(ImageAttachment(source(str(n)), PNG) for n in range(1, 4))
        result = await self.adapter(max_images=2).describe(images, '比较')
        self.assertEqual(len(result.sources), 2)
        self.assertEqual(result.failures[0].source.message_id, '3')
        self.assertEqual(result.failures[0].reason, 'vision_image_limit')
        result = await self.adapter(max_image_bytes=16).describe((self.image,), '')
        self.assertEqual(result.failures[0].reason, 'vision_image_too_large')
        result = await self.adapter(max_batch_bytes=100).describe(images[:2], '')
        self.assertEqual(result.sources, (source('1'),))
        self.assertEqual(result.failures[0].source, source('2'))
        self.assertEqual(result.failures[0].reason, 'vision_batch_limit')

    async def test_valid_images_still_describe_when_another_image_is_invalid(self):
        result = await self.adapter().describe((self.image, ImageAttachment(source('124'), b'invalid')), '看看')
        self.assertEqual(result.sources, (source(),))
        self.assertEqual(result.failures[0].source, source('124'))
        self.assertEqual(result.failures[0].reason, 'vision_image_invalid')

    async def test_mixed_sessions_and_duplicate_sources_never_reach_provider(self):
        for images in ((self.image, self.image), (self.image,
                ImageAttachment(source('125', session='wechat:private:wxid_bob'), PNG))):
            with self.assertRaisesRegex(ValueError, 'vision_source_mismatch'):
                await self.adapter().describe(images, 'test')
        self.assertEqual(self.models, [])

    async def test_upstream_errors_and_invalid_output_are_safe_failures(self):
        for response, error in [('', None), ('text', RuntimeError('secret-canary'))]:
            self.provider = FakeProvider(response, error)
            result = await self.adapter().describe((self.image,), '看图')
            self.assertEqual(result.text, '')
            self.assertEqual(result.sources, ())
            self.assertIn(result.failures[0].reason, ('vision_request_failed', 'vision_response_invalid'))
            self.assertNotIn('secret-canary', str(result))
            self.assertTrue(self.provider.closed)

    async def test_provider_boundary_is_checked_before_transmitting_image(self):
        self.provider.client.base_url = 'https://unapproved.invalid/v1'
        result = await self.adapter().describe((self.image,), '看图')
        self.assertEqual(result.failures[0].reason, 'vision_request_failed')
        self.assertEqual(self.provider.calls, [])
        self.assertTrue(self.provider.closed)

    async def test_cancellation_propagates_and_closes_provider(self):
        self.provider.error = asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            await self.adapter().describe((self.image,), '看图')
        self.assertTrue(self.provider.closed)

    def test_decode_rejects_signature_only_payload_and_bad_settings(self):
        self.assertEqual(validate_image_bytes(PNG), 'image/png')
        with self.assertRaisesRegex(ValueError, 'vision_image_invalid'):
            validate_image_bytes(PNG[:32])
        for args in [(1, ''), (True, ''), (True, 'bad model')]:
            with self.assertRaises(ValueError):
                VisionSettings(*args)


if __name__ == '__main__':
    unittest.main()
