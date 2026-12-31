# AstraChat

一个运行在本地的微信 AI 角色聊天工具。它基于 [AstrBot](https://github.com/AstrBotDevs/AstrBot)，配有一套桌面控制台和协调插件，用来把大模型、角色设定、长期记忆和 Windows 微信连在一起。

相比直接把微信消息丢给大模型，AstraChat 更关注日常聊天里的自然感：对方连发几条消息会先合并理解，回复时像真人一样分句发出；每个群和私聊的对话上下文、核心摘要和成员记忆相互隔离，也能随时在界面里翻看、修改或备份。

![AstraChat 控制中心首页](docs/images/home.png)

## 主要功能

- **多账号与一键启停**：在首页管理多个本地微信账号，统一查看 Docker、回复服务与微信监听的启动状态，支持浅色 / 深色主题切换。
- **像真人一样的聊天节奏**：支持消息聚合（短时间内的连发消息合并处理）和分段回复（按自然节奏拆成多条气泡发出），不会动辄刷出一整屏长文。
- **上下文管理与核心记忆**：按群聊和私聊分别记录近期对话与核心摘要，支持手动编辑、备份和一键清空，避免聊久了串台或失忆。
- **成员长期记忆与世界书**：群聊中可以记住不同成员的习惯和偏好，并支持按关键词触发的世界书设定，让角色记住你们圈子里的梗和背景。
- **角色卡管理**：内置可视化角色库，可以新建、编辑、切换不同角色卡，随时调整说话风格。
- **定时主动发送**：支持给指定微信群或好友设置单次 / 每日 / 每周定时任务，既可以发送固定文案，也可以让角色结合当前人设现场生成一句发出去。
- **联网、识图与可选语音**：支持接入联网搜索和视觉识图模型；如果本地配置了 IndexTTS 和 FunASR，也支持扩展本地语音能力。

## 界面预览

### 上下文与记忆管理

左侧切换私信与群聊，中间查看和编辑对话历史，右侧直接维护核心记忆、自动总结间隔以及会话备份。顶部标签页可进一步切换到「长期记忆」和「世界书」。

![上下文与记忆管理](docs/images/context.png)

### 角色卡管理

集中管理多个角色设定，支持新建、预览和一键切换当前使用的角色。

![角色卡管理](docs/images/personas.png)

### 模型与功能配置

在图形界面里配置 DeepSeek 或 OpenAI 兼容接口（如 Kouri）、回复模型、识图模型与联网搜索，不必手动改配置文件。

![自定义配置](docs/images/settings.png)

## 快速开始

### 运行环境

- Windows 10 / 11（桌面微信桥接与原生窗口需要 Windows + WebView2）
- Python 3.12 与 [uv](https://docs.astral.sh/uv/)
- Node.js 22.12+（或 24 LTS）
- Docker Desktop（用于运行本地 AstrBot 容器）

### 安装与启动控制台

```powershell
# 1. 安装 Python 依赖
uv sync --frozen

# 2. 构建前端控制台
cd console-ui
npm ci
npm run build
cd ..

# 3. 启动本地控制台（浏览器访问 http://127.0.0.1:5178/）
.venv/Scripts/python.exe -X utf8 scripts/serve_console_preview.py
```

也可以直接双击根目录的 `启动控制台预览.cmd` 打开浏览器版控制台。如果已经配置好桌面微信环境，使用独立环境启动桌面端：

```powershell
.runtime/wechat-native/.venv/Scripts/python.exe -X utf8 scripts/start_wechat_desktop.py
```

如需构建本地 AstrBot 镜像或打包桌面启动器：

```powershell
# 构建 AstrBot 本地镜像
docker compose build astrbot

# 打包本地桌面可执行文件
.venv/Scripts/python.exe -X utf8 scripts/build_local_exe.py
```

### 运行测试

```powershell
# Python 单元测试
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests

# 前端测试
cd console-ui
npm test
```

## 关于微信桥接与版本说明

本仓库只包含 AstraChat 自有的控制台、AstrBot 插件和调度脚本，**不包含**账号凭据、聊天记录、模型权重或微信 DLL 文件。

- Windows 桌面微信原生桥接依赖外部上游组件（`Prometheus-first/helper`）提供的源码与 DLL，需要单独放置在本机 `work/` 目录并匹配对应微信客户端版本。
- 当前代码已验证适配到 **Windows 微信 4.2.0.53**（及更早的 4.2.0.12）；升级到更高版本微信后需要重新适配底层桥接 DLL。
- 独立环境搭建、本地语音组件（IndexTTS / FunASR）以及微信依赖细节见 [docs/WINDOWS-WECHAT.md](docs/WINDOWS-WECHAT.md)。

## 目录结构

```text
AstraChat/
├── console-ui/                        # React + TypeScript + Ant Design 前端控制台
├── plugins/astrbot_plugin_roleplay_gateway/  # AstrBot 角色回复、记忆、分段与工具插件
├── scripts/                           # 微信桥接调度、控制台后端、配置与打包脚本
├── config/                            # 各类本地配置的示例模板（*.example.json）
├── personas/                          # 示例角色卡
├── docs/                              # 补充文档与界面截图
└── tests/                             # 单元测试与协议回归测试
```

## 第三方组件与声明

项目依赖 AstrBot、React、Ant Design 等开源组件，具体来源与许可边界见 [THIRD_PARTY.md](THIRD_PARTY.md)。
