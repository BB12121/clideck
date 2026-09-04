# 内置 BiliNote 后端设计

## 背景与目标

CliDeck 当前通过 `BiliNoteBridge` 调用用户电脑上单独检出的 BiliNote 项目。目标是把 BiliNote 后端源码纳入 CliDeck，使用户只需要获取一个仓库即可使用视频导入、下载、转写、截图、笔记生成、模型配置、Cookie 配置和时间点学习对话，同时保持已有 BiliNote 数据、任务语义和工作台功能不变。

本次改造是“代码内置、界面统一、数据兼容”，不是重写 BiliNote 的业务逻辑。BiliNote 原有后端 API 作为内部稳定接口继续存在，CliDeck 工作台负责前端适配和生命周期管理。

## 范围

### 必须保留

- BiliNote 原有后端下载器：Bilibili、YouTube、抖音、快手、本地文件和音频来源。
- 原有转写实现和模型选择，包括本地 Whisper、Bcut、Groq 等已支持方式。
- 原有笔记生成参数：平台、质量、目录、链接、截图、视频理解、采样间隔、拼图尺寸、风格和自定义要求。
- 原有模型供应商和模型管理 API，包括 OpenAI/GPT、Qwen、DeepSeek 及 OpenAI-compatible 配置。
- 下载 Cookie、FFmpeg 健康检查、任务状态、失败重试和历史笔记文件格式。
- 当前 CliDeck 的视频研习室、时间点问答、上下文、版本和动态笔记功能。
- 已有外置 BiliNote 目录作为兼容回退，避免已有用户的数据和配置突然不可用。

### 不在本次范围

- 不复制 BiliNote 的 `node_modules`、Python 虚拟环境、Whisper/LLM 模型权重、视频缓存、日志、数据库和个人配置。
- 不在 CliDeck 进程内重新实现 BiliNote 的下载、转写或笔记算法。
- 不强制迁移已有 BiliNote 数据；旧目录可以直接继续使用。
- 不改变 BiliNote 上游 API 的请求字段和响应语义，除非为了安全地做路径或进程隔离。

## 方案决策

### 1. 内置源码位置

将 BiliNote 后端源码放在 `agent_console/vendor/bilinote_backend/`，保留其 `app/`、`events/`、`main.py`、`ffmpeg_helper.py` 和必要的静态资源目录。保留上游 `LICENSE` 和一份第三方说明文件，标出上游仓库、版本/提交和本项目修改范围。

不将源码放在顶层 `app/`，避免与 CliDeck 的 `app.py` 和 `agent_console` 包发生 Python 模块名冲突。

### 2. 运行方式

内置后端作为独立子进程启动，而不是直接挂载进 CliDeck FastAPI 进程：

1. `BiliNoteBridge` 解析内置代码根目录和运行时数据根目录。
2. 以 CliDeck 当前 Python 环境启动 `vendor/bilinote_backend/main.py`，工作目录固定为内置后端目录。
3. BiliNote 继续监听本机回环地址上的独立端口；CliDeck 通过现有桥接方法调用它。
4. CliDeck 退出或重启时只回收自己启动的 BiliNote 子进程，不杀掉用户手动启动且不属于当前实例的进程。
5. 健康检查、端口冲突、启动超时和依赖缺失都转换为工作台可读的状态和错误信息。

采用子进程可以隔离 BiliNote 的全局数据库、事件处理器、后台任务和重型转写库，避免影响 CliDeck 主进程；调用方仍只有一个小的 `BiliNoteBridge` 接口，满足深模块和可测试的 seam 设计。

### 3. 代码根目录与数据根目录

代码和可变数据分离：

- 内置代码：随 Git 仓库发布，只读使用。
- 默认运行时数据：使用平台用户数据目录下的 `CliDeck/bilinote/`，包含 `note_results`、`uploads`、`data/video-cache`、数据库、Cookie 和模型缓存。
- `CLIDECK_BILINOTE_ROOT`：保留为旧版外置 BiliNote 代码根目录覆盖项。
- `CLIDECK_BILINOTE_DATA_ROOT`：指定可变数据根目录，支持将现有 BiliNote 的数据目录原样接入。
- 现有 `.env` 中的 BiliNote 路径项优先于默认值，但不得把密钥写入 Git 跟踪文件。

桥接层向 BiliNote 子进程注入绝对路径环境变量，使相对路径不会因工作目录变化而写入仓库源码目录。历史笔记读取优先使用配置的数据根目录；首次运行时只创建空目录，不自动复制或删除用户文件。

### 4. 依赖安装

将上游后端依赖整理为仓库内的 `requirements-bilinote.txt`，保留可追溯的版本约束；启动脚本和手动安装文档在 CliDeck 虚拟环境中安装 CliDeck 与 BiliNote 后端依赖。启动前增加导入预检，明确报告缺失的包、FFmpeg 和模型缓存状态。

不提交模型权重。首次使用本地转写时，按 BiliNote 原有逻辑下载或使用用户已配置的模型目录；GPU/CUDA 仍由用户当前 Python、驱动和 PyTorch 环境决定。

### 5. 前端设置适配

在工作台设置区域增加“视频笔记引擎”设置，不再要求用户打开 BiliNote 原版前端。设置页通过 CliDeck 后端代理调用原有配置接口，至少覆盖：

- 供应商增删改、启用状态和连通性测试。
- 模型列表、模型新增、删除和启用状态。
- OpenAI-compatible 的 API Key、Base URL、模型名和默认模型选择。
- 各平台下载 Cookie 的读取和保存。
- 转写引擎、视频/截图/笔记存储目录和基本运行状态。
- FFmpeg、BiliNote 后端、模型和数据目录的健康检查。

敏感值读取时只返回掩码或是否已配置；保存接口支持只更新单项，前端不会把已有密钥回填到普通文本输入框。视频生成页继续复用同一组模型和路径配置，避免出现第二套配置源。

### 6. CliDeck 与 BiliNote 的接口

保留现有 `BiliNoteBridge` 的深接口：

- `status()` / `start_engine()` / `start()`：运行时状态和启动。
- `generation_options()`、`create_generation_task()`、`generation_task()`：生成选项、任务创建、轮询和重试。
- `study_options()`、`study_chat()`、`study_frame()`：模型选择、时间点问答和截图。
- `note_output_dir()`、上传和历史读取：沿用 BiliNote 文件格式。

新增配置代理方法时，统一使用一个内部请求适配器，集中处理端口、超时、错误包装和敏感字段过滤，而不是在多个路由中重复拼接 BiliNote URL。

### 7. 失败与兼容策略

- 内置后端不存在或依赖不完整：状态页显示具体缺失项，并提供安装命令，不回退到破坏性行为。
- 内置端口被占用：先探测端口上的 `/api/sys_check` 是否为兼容 BiliNote；若不是，报告冲突并建议修改端口。
- 旧版外置 BiliNote 可用：用户显式设置 `CLIDECK_BILINOTE_ROOT` 时继续使用该目录。
- 内置后端启动失败：保留已有 CliDeck 页面和历史数据，生成任务显示可重试错误；不删除已存在的视频、音频、转写或笔记文件。
- BiliNote 任务仍由 BiliNote 自己持久化状态，CliDeck 的 `.clideck-study` sidecar 继续只保存会话、对话、版本和修订关系。

## 数据流

```text
工作台前端
   │  /api/video-learning/*、/api/video-notes/settings/*
   ▼
CliDeck FastAPI
   │  BiliNoteBridge（统一路径、进程、超时和错误）
   ▼
内置 BiliNote 后端子进程
   │
   ├─ BiliNote 数据根目录：笔记、任务、上传、视频缓存、数据库、Cookie
   └─ 模型/转写/下载依赖
```

原生视频研习室和配置页读取同一份 BiliNote 数据；不会为了内置模式再建立一套平行笔记库。

## 测试与验收

### 单元测试

- `BiliNoteBridge` 在内置根目录、外置覆盖根目录和缺失根目录下的解析结果。
- 数据根目录注入、路径隔离、端口探测、启动超时、进程回收和错误包装。
- 配置代理的字段校验、敏感值掩码和 BiliNote 错误响应转换。
- 旧版生成任务、历史笔记、版本、对话和图片路径在内置模式下仍可读取。

### 集成测试

- 使用临时数据根目录启动内置后端，完成 `/api/sys_check`、模型配置读取、任务创建/轮询和学习对话健康检查。
- 使用本地短视频或测试夹具验证下载/转写流程不会写入源码目录。
- 前端设置保存后，重新加载生成页可看到同一模型、Cookie 状态和存储目录。
- 内置模式和 `CLIDECK_BILINOTE_ROOT` 外置模式读取同一份旧笔记时，章节、图片、时间点和对话结果一致。

### 验收标准

1. 新电脑只获取 CliDeck 仓库并按文档安装依赖，即可启动视频笔记功能，不需要另行获取 BiliNote 仓库。
2. 原 BiliNote 的核心视频处理和配置能力在工作台中可用，现有视频研习室能力不回退。
3. 已有 BiliNote 数据可通过数据根目录直接复用，未配置外置路径时使用 CliDeck 的默认数据目录。
4. 仓库中不存在 API Key、Cookie、视频、模型权重、数据库和运行日志。
5. README 和第三方说明完整保留 BiliNote 及其依赖的许可证和版权归属。

## 发布与许可证

BiliNote 原有 MIT License 和版权声明必须随内置源码保留；CliDeck 的新增代码使用 CliDeck 自身许可证声明。README 增加“内置 BiliNote 后端”与“第三方许可证”章节，说明上游仓库、集成方式和修改范围。BiliNote 依赖的其他第三方代码仍按各自许可证执行，不能因为主项目使用 MIT 就自动变更许可证。

