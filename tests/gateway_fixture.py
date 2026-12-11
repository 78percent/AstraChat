"""AstrBot and model stubs for the desktop WeChat gateway fixtures."""

import asyncio
import hashlib
import importlib.util
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Preload shared dependencies outside patch.dict(sys.modules).
from plugins.astrbot_plugin_roleplay_gateway import gate  # noqa: F401


def load_adapter():
    modules = {name: types.ModuleType(name) for name in (
        "astrbot", "astrbot.api", "astrbot.api.event", "astrbot.api.star",
    )}
    api = modules["astrbot.api"]
    api.AstrBotConfig = dict
    api.logger = types.SimpleNamespace(info=lambda text: None, warning=lambda text: None)
    modules["astrbot.api.event"].filter = types.SimpleNamespace(
        on_astrbot_loaded=lambda: lambda fn: fn,
    )
    star = modules["astrbot.api.star"]
    star.Context = object

    class FakeStar:
        def __init__(self, context):
            self.context = context

    star.Star = FakeStar
    star.StarTools = types.SimpleNamespace(get_data_dir=lambda name: None)
    star.register = lambda *args: lambda cls: cls
    spec = importlib.util.spec_from_file_location(
        "plugins.astrbot_plugin_roleplay_gateway._adapter_contract",
        ROOT / "plugins/astrbot_plugin_roleplay_gateway/main.py",
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


adapter = load_adapter()


class RoleplayFixture:
    async def asyncSetUp(self):
        from test_provider_gate import Backend, FakeProvider, FakeClient, FakeStream, response
        from plugins.astrbot_plugin_roleplay_gateway import provider_gate as pg
        asyncio.get_running_loop().set_debug(False)
        self.temp = tempfile.TemporaryDirectory(prefix="native-adapter-", dir=ROOT / "tests")
        self.backend = Backend(FakeStream([
            response('{"speech":["中性模型测试成功。"]}'), response("", chunk=False),
        ]))
        self.provider = FakeProvider(self.backend)
        self.provider.provider_config["id"] = "deepseek-flash-official"
        self.provider.client.base_url = "https://api.deepseek.com/v1"
        self.provider.get_model = lambda: "deepseek-flash"
        self.context = types.SimpleNamespace(get_provider_by_id=lambda name: self.provider)
        self.contract = patch.object(pg, "_runtime_contract", return_value=(
            pg.ASTRBOT_VERSION, pg.OPENAI_VERSION, FakeProvider, FakeClient))
        self.contract.start()
        self.data_root = Path(self.temp.name) / "data"
        self.plugin_data = self.data_root / "plugin_data" / adapter.PLUGIN_NAME
        adapter.StarTools.get_data_dir = lambda name: self.plugin_data
        self.persona_path = self.data_root / "roleplay/personas/test-character.txt"
        self.persona_path.parent.mkdir(parents=True)
        self.persona_path.write_text("你是热爱天文的图书馆向导，认真解释问题。", encoding="utf-8")
        self.config = dict(
            mode="roleplay_stream", persona_id="library-guide", persona_name="图书馆向导",
            persona_filename=self.persona_path.name,
            persona_sha256=hashlib.sha256(self.persona_path.read_bytes()).hexdigest(),
        )
        self.plugin = adapter.RoleplayGateway(self.context, self.config)
        self.logs = []
        self.plugin._emit = self.logs.append

    async def asyncTearDown(self):
        await self.plugin.terminate()
        self.contract.stop()
        self.temp.cleanup()
