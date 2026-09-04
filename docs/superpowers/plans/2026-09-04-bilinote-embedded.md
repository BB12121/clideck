# 内置 BiliNote 后端实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 BiliNote 后端源码、运行时和配置能力纳入 CliDeck，使用户只需获取一个仓库即可使用原版视频笔记能力，并继续使用现有工作台界面。

**Architecture:** BiliNote 后端源码以 vendor snapshot 放入 CliDeck，仍以独立子进程运行；`BiliNoteBridge` 负责代码根目录、数据根目录、进程、端口和错误的统一接口。CliDeck FastAPI 为 BiliNote 配置 API 提供安全代理，React 工作台提供模型、Cookie、转写和存储设置页面；已有外置 BiliNote 根目录保留为显式兼容回退。

**Tech Stack:** Python 3.10+, FastAPI, Uvicorn, subprocess, pytest/unittest, React 19, TypeScript, Vite, Vitest。

**Spec:** `docs/superpowers/specs/2026-09-04-bilinote-embedded-design.md`

## Global Constraints

- 不删除或覆盖工作区现有未提交修改；每个任务只添加或修改本任务列出的文件。
- BiliNote 后端仍使用原有 API 和任务/笔记 JSON 格式；CliDeck 只做适配，不复制业务算法。
- 内置代码目录只读，视频、音频、转写、截图、数据库、Cookie、模型和日志全部写入用户数据目录。
- 默认启动不要求 BiliNote 原版前端；工作台是唯一用户界面，外置根目录模式继续可用。
- 不把 `.env`、API Key、Cookie、视频、模型权重、数据库、日志或 `node_modules` 加入 Git。
- 上游 BiliNote MIT 版权声明、许可证和第三方依赖说明必须随源码发布。
- 所有新增后端接口都必须有 Python 测试；所有新增前端交互都必须有 Vitest/Testing Library 测试。

---

### Task 1: Vendor BiliNote 后端源码与许可证

**Files:**
- Create: `agent_console/vendor/bilinote_backend/`（来自 BiliNote `backend/` 的源码和必要静态目录）
- Create: `agent_console/vendor/bilinote_backend/.env.example`
- Create: `agent_console/vendor/bilinote_backend/README.md`
- Create: `requirements-bilinote.txt`
- Create: `THIRD_PARTY_NOTICES.md`
- Modify: `pyproject.toml`
- Test: `tests/agent_console/test_bilinote_vendor.py`

**Interfaces:**
- Produces a filesystem root containing `main.py`, `app/`, `events/`, and `ffmpeg_helper.py`; later tasks launch that root as a child process.
- Produces a dependency manifest consumed by the launchers in Task 3.

- [ ] **Step 1: Write the failing vendor manifest test**

```python
from pathlib import Path

VENDOR = Path(__file__).parents[2] / "agent_console" / "vendor" / "bilinote_backend"


def test_bundled_bilinote_backend_contains_runtime_entrypoints() -> None:
    assert (VENDOR / "main.py").is_file()
    assert (VENDOR / "app" / "__init__.py").is_file()
    assert (VENDOR / "events" / "__init__.py").is_file()
    assert (VENDOR / "ffmpeg_helper.py").is_file()
    assert (VENDOR / "LICENSE").is_file()


def test_vendor_tree_does_not_include_runtime_payloads() -> None:
    forbidden = {"node_modules", "uploads", "logs", "note_results", "data", ".venv"}
    assert not any(path.name in forbidden for path in VENDOR.rglob("*"))
```

- [ ] **Step 2: Run the test to verify the snapshot is absent**

Run: `python -m pytest tests/agent_console/test_bilinote_vendor.py -q`

Expected: FAIL because the bundled backend directory has not been created.

- [ ] **Step 3: Copy only the upstream backend source and required static assets**

Copy `C:\Users\bihao\Desktop\BiliNote\backend\` into `agent_console/vendor/bilinote_backend/`, excluding `.venv`, `__pycache__`, `.pytest_cache`, `data`, `uploads`, `logs`, `models`, `note_results`, `bili_note.db`, runtime logs, and generated screenshots. Preserve every Python package, `static` directory required by the API, fonts used by exports, `requirements.txt`, `Dockerfile*`, and the upstream `LICENSE`.

Add `agent_console/vendor/bilinote_backend/.env.example` with safe defaults:

```dotenv
BACKEND_HOST=127.0.0.1
BACKEND_PORT=8483
NOTE_OUTPUT_DIR=note_results
OUT_DIR=static/screenshots
TRANSCRIBER_TYPE=fast-whisper
```

Add `THIRD_PARTY_NOTICES.md` with the upstream repository URL, the BiliNote commit used for the snapshot, the original copyright line, the MIT license location, and a separate entry for `Evil0ctal/Douyin_TikTok_Download_API` if its code is present in the snapshot.

Create `requirements-bilinote.txt` by copying the upstream `backend/requirements.txt` with its pinned versions unchanged; do not include a local path or secret value.

Add `agent_console/vendor/__init__.py` and update `pyproject.toml` package-data so source distributions include `vendor/bilinote_backend/**/*.py`, `*.txt`, `*.md`, `*.json`, `*.css`, `*.js`, and font files without treating the vendored `app` package as CliDeck's top-level import package.

- [ ] **Step 4: Run the test to verify the snapshot and exclusions**

Run: `python -m pytest tests/agent_console/test_bilinote_vendor.py -q`

Expected: PASS; no forbidden runtime directory is tracked under the vendor tree.

- [ ] **Step 5: Commit the vendored source only**

```bash
git add agent_console/vendor requirements-bilinote.txt THIRD_PARTY_NOTICES.md pyproject.toml tests/agent_console/test_bilinote_vendor.py
git commit -m "feat: vendor BiliNote backend runtime"
```

### Task 2: Add an isolated BiliNote runtime path and process module

**Files:**
- Create: `agent_console/bilinote_runtime.py`
- Modify: `agent_console/bilinote.py`
- Modify: `agent_console/server.py`
- Test: `tests/agent_console/test_bilinote.py`

**Interfaces:**
- `BiliNoteRuntimePaths.from_environment(env: Mapping[str, str], package_root: Path) -> BiliNoteRuntimePaths`
- `BiliNoteRuntimePaths.code_root: Path`, `.data_root: Path`, `.note_output_dir: Path`, `.env_path: Path`
- `BiliNoteRuntimePaths.environment(base: Mapping[str, str]) -> dict[str, str]`
- `BiliNoteBridge.from_environment()` uses the bundled root unless `CLIDECK_BILINOTE_ROOT` is explicitly set.
- `BiliNoteBridge.stop_engine() -> dict[str, Any]` stops only processes recorded by this bridge instance.

- [ ] **Step 1: Write failing path-resolution tests**

```python
from pathlib import Path

from agent_console.bilinote_runtime import BiliNoteRuntimePaths


def test_default_runtime_uses_bundled_code_and_user_data(tmp_path: Path) -> None:
    paths = BiliNoteRuntimePaths.from_environment({}, tmp_path / "package")
    assert paths.code_root == (tmp_path / "package" / "vendor" / "bilinote_backend").resolve()
    assert paths.data_root.name == "bilinote"
    assert paths.note_output_dir == paths.data_root / "note_results"


def test_external_root_is_explicit_compatibility_override(tmp_path: Path) -> None:
    external = tmp_path / "BiliNote"
    paths = BiliNoteRuntimePaths.from_environment(
        {"CLIDECK_BILINOTE_ROOT": str(external), "CLIDECK_BILINOTE_DATA_ROOT": str(tmp_path / "data")},
        tmp_path / "package",
    )
    assert paths.code_root == external.resolve()
    assert paths.data_root == (tmp_path / "data").resolve()


def test_environment_injects_absolute_bilinote_paths(tmp_path: Path) -> None:
    paths = BiliNoteRuntimePaths.from_environment({}, tmp_path / "package")
    env = paths.environment({"PATH": "x"})
    assert env["NOTE_OUTPUT_DIR"] == str(paths.note_output_dir)
    assert env["OUT_DIR"] == str(paths.data_root / "static" / "screenshots")
    assert env["DATA_DIR"] == str(paths.data_root)
```

- [ ] **Step 2: Run the tests to verify the runtime module is missing**

Run: `python -m pytest tests/agent_console/test_bilinote.py -q`

Expected: FAIL with an import error for `agent_console.bilinote_runtime`.

- [ ] **Step 3: Implement the runtime resolver**

Use `Path(__file__).resolve().parent / "vendor" / "bilinote_backend"` as the bundled code root. Resolve data under `%LOCALAPPDATA%/CliDeck/bilinote` on Windows, `$XDG_DATA_HOME/CliDeck/bilinote` on Unix when set, otherwise `~/.local/share/CliDeck/bilinote`. Allow `CLIDECK_BILINOTE_DATA_ROOT` to override the data root and create only the required empty directories.

The `environment()` method must set `BACKEND_HOST=127.0.0.1`, `BACKEND_PORT`, `NOTE_OUTPUT_DIR`, `OUT_DIR`, `DATA_DIR`, `BILIBILI_COOKIES_FILE`, `STATIC`, and `PYTHONUNBUFFERED=1`; preserve unrelated variables from the caller. Store the runtime `.env` outside the repository and never read the vendored `.env` as a source of secrets.

- [ ] **Step 4: Update `BiliNoteBridge` to use the runtime module**

Replace the default `Path.home() / "Desktop" / "BiliNote"` resolution with `BiliNoteRuntimePaths.from_environment(...)`. Keep `CLIDECK_BILINOTE_ROOT` as an explicit override. Use the resolved data root for `_note_output_dir()` and pass `runtime.environment(os.environ.copy())` to `_start_process()`.

`start_engine()` must require only `main.py` and the backend package; it must not require the old BiliNote frontend or `pnpm`. Keep `start()` as a compatibility method that may launch an external frontend when one exists. Add `runtime_mode` (`bundled` or `external`) and `data_root` to `status()` so the workbench can explain which copy is active.

- [ ] **Step 5: Run bridge tests**

Run: `python -m pytest tests/agent_console/test_bilinote.py -q`

Expected: PASS, including existing bridge tests and the new bundled/external status assertions.

- [ ] **Step 6: Commit the runtime seam**

```bash
git add agent_console/bilinote_runtime.py agent_console/bilinote.py agent_console/server.py tests/agent_console/test_bilinote.py
git commit -m "feat: run bundled BiliNote backend through bridge"
```

### Task 3: Install dependencies and expose unified startup diagnostics

**Files:**
- Modify: `start-clideck.ps1`
- Modify: `start-clideck-desktop.ps1`
- Modify: `run.sh`
- Modify: `README.md`
- Modify: `tests/agent_console/test_start_scripts.py`
- Create: `tests/agent_console/test_bilinote_runtime_startup.py`

**Interfaces:**
- Launchers install `requirements-bilinote.txt` into the same CliDeck virtual environment once, then start only `app:app`.
- Existing `/api/video-notes/status` and `/api/video-learning/generation/start` report missing Python imports, FFmpeg, port conflicts and backend readiness without requiring the original BiliNote frontend.

- [ ] **Step 1: Write launcher contract tests**

```python
from pathlib import Path


ROOT = Path(__file__).parents[2]


def test_windows_launcher_installs_bilinote_requirements() -> None:
    text = (ROOT / "start-clideck.ps1").read_text(encoding="utf-8")
    assert "requirements-bilinote.txt" in text
    assert "BiliNote" in text


def test_unix_launcher_installs_bilinote_requirements() -> None:
    text = (ROOT / "run.sh").read_text(encoding="utf-8")
    assert "requirements-bilinote.txt" in text
```

- [ ] **Step 2: Run tests before launcher changes**

Run: `python -m pytest tests/agent_console/test_start_scripts.py -q`

Expected: FAIL on the new assertions.

- [ ] **Step 3: Add idempotent dependency installation**

After installing CliDeck editable dependencies, have each launcher run:

```powershell
& $VenvPython -m pip install -r "$Root\requirements-bilinote.txt"
if ($LASTEXITCODE -ne 0) { throw "BiliNote backend dependency installation failed." }
```

and the Unix launcher run:

```bash
if ! python -c "import fastapi, yt_dlp, faster_whisper" 2>/dev/null; then
  pip install -q -r requirements-bilinote.txt
fi
```

Do not install `BillNote_frontend` dependencies in the normal CliDeck startup path. Keep the desktop launcher on the same installation path so both launch modes behave identically.

- [ ] **Step 4: Add runtime diagnostics to the module status**

Have `BiliNoteBridge.status()` include `dependency_status` with `missing_python_packages`, `ffmpeg_available`, `port_available`, and `action`. A missing dependency must not throw from the status endpoint; `start_engine()` raises a user-readable error listing the missing package names.

- [ ] **Step 5: Run launcher and Python tests**

Run: `python -m pytest tests/agent_console/test_start_scripts.py tests/agent_console/test_bilinote_runtime_startup.py -q`

Expected: PASS without starting a real video task.

- [ ] **Step 6: Commit startup changes**

```bash
git add start-clideck.ps1 start-clideck-desktop.ps1 run.sh README.md tests/agent_console/test_start_scripts.py tests/agent_console/test_bilinote_runtime_startup.py
git commit -m "feat: install and diagnose bundled BiliNote runtime"
```

### Task 4: Add a safe CliDeck configuration interface for BiliNote

**Files:**
- Create: `agent_console/bilinote_settings.py`
- Modify: `agent_console/bilinote.py`
- Modify: `agent_console/server.py`
- Modify: `agent_console/frontend/src/lib/client.ts`
- Modify: `agent_console/frontend/src/lib/types.ts`
- Test: `tests/agent_console/test_bilinote_settings.py`
- Test: `tests/agent_console/test_server.py`

**Interfaces:**
- `BiliNoteSettingsService.snapshot() -> dict[str, Any]`
- `BiliNoteSettingsService.update_runtime(payload: dict[str, Any]) -> dict[str, Any]`
- `BiliNoteBridge.list_providers()`, `get_provider(provider_id)`, `save_provider(payload)`, `test_provider(payload)`
- `BiliNoteBridge.list_models()`, `create_model(payload)`, `delete_model(model_id)`, `enabled_models(provider_id)`
- `BiliNoteBridge.get_cookie(platform)`, `set_cookie(platform, cookie)`, `system_health()`
- CliDeck routes under `/api/video-learning/settings/*` return normalized JSON and never return plaintext secrets.

- [ ] **Step 1: Write failing service and route tests**

```python
class FakeBridge:
    def __init__(self):
        self.calls = []

    def list_providers(self):
        return [{"id": "openai", "name": "OpenAI", "api_key": "sk-secret", "base_url": "x"}]


def test_settings_snapshot_masks_api_keys():
    fake_bridge = FakeBridge()
    snapshot = BiliNoteSettingsService(fake_bridge).snapshot()
    assert snapshot["providers"][0]["api_key_configured"] is True
    assert "sk-secret" not in repr(snapshot)


def test_update_runtime_rejects_repository_path(tmp_path):
    fake_bridge = FakeBridge()
    service = BiliNoteSettingsService(fake_bridge, repository_root=tmp_path / "repo")
    result = service.update_runtime({"data_root": str(tmp_path / "repo" / "outputs")})
    assert result["ok"] is False
    assert result["reason"] == "data_root_must_not_be_inside_repository"
```

Add a FastAPI test that `GET /api/video-learning/settings` returns `providers`, `models`, `cookies`, `runtime`, and `health`, and that `POST /api/video-learning/settings/providers` forwards only validated fields.

- [ ] **Step 2: Run tests to verify the settings module is absent**

Run: `python -m pytest tests/agent_console/test_bilinote_settings.py tests/agent_console/test_server.py -q`

Expected: FAIL because the service and settings routes do not exist.

- [ ] **Step 3: Implement the settings adapter**

Use one adapter in `agent_console/bilinote_settings.py` to call the original BiliNote endpoints (`/api/get_all_providers`, `/api/add_provider`, `/api/update_provider`, `/api/connect_test`, `/api/model_list`, `/api/models`, `/api/models/delete/{id}`, `/api/model_enable/{provider_id}`, `/api/get_downloader_cookie/{platform}`, `/api/update_downloader_cookie`, `/api/sys_health`). Normalize each response through the existing bridge error handling.

The provider response must replace `api_key` and cookies with `api_key_configured: bool` / `cookie_configured: bool`; an update request accepts an omitted secret to mean “keep existing value”, and an empty secret explicitly clears it. Runtime settings are stored in the existing CliDeck user-state directory and validated so `data_root` cannot resolve inside the repository or vendor tree. Changes to `data_root` return `restart_required: true` and do not silently move files.

- [ ] **Step 4: Register the routes and client types**

Add these routes in `server.py`:

```text
GET  /api/video-learning/settings
PUT  /api/video-learning/settings/runtime
POST /api/video-learning/settings/providers
POST /api/video-learning/settings/providers/test
DELETE /api/video-learning/settings/providers/{provider_id}
POST /api/video-learning/settings/models
DELETE /api/video-learning/settings/models/{model_id}
GET  /api/video-learning/settings/cookies/{platform}
PUT  /api/video-learning/settings/cookies/{platform}
GET  /api/video-learning/settings/health
```

Add matching TypeScript types and client methods. Client errors must surface the backend `detail` string in the existing toast path, not leave a pending promise.

- [ ] **Step 5: Run backend and TypeScript tests**

Run: `python -m pytest tests/agent_console/test_bilinote_settings.py tests/agent_console/test_server.py -q`

Run: `npm --prefix agent_console/frontend run typecheck`

Expected: PASS; no secret appears in any JSON response or test snapshot.

- [ ] **Step 6: Commit the settings API**

```bash
git add agent_console/bilinote_settings.py agent_console/bilinote.py agent_console/server.py agent_console/frontend/src/lib/client.ts agent_console/frontend/src/lib/types.ts tests/agent_console/test_bilinote_settings.py tests/agent_console/test_server.py
git commit -m "feat: expose BiliNote settings through CliDeck"
```

### Task 5: Build the unified video-notes settings page

**Files:**
- Create: `agent_console/frontend/src/features/video-notes/VideoNotesSettingsPage.tsx`
- Modify: `agent_console/frontend/src/App.tsx`
- Modify: `agent_console/frontend/src/lib/router.ts`
- Modify: `agent_console/frontend/src/features/video-notes/VideoNotesPage.tsx`
- Modify: `agent_console/frontend/src/styles.css`
- Test: `agent_console/frontend/src/features/video-notes/VideoNotesSettingsPage.test.tsx`

**Interfaces:**
- Route `/video-notes/settings` renders `VideoNotesSettingsPage` and returns to `/video-notes` without a full page reload.
- The page consumes the Task 4 client methods and emits only validated settings payloads.

- [ ] **Step 1: Write failing UI tests**

```tsx
it("renders provider, model, cookie, runtime and health sections", async () => {
  render(<VideoNotesSettingsPage navigate={vi.fn()} />);
  expect(await screen.findByRole("heading", { name: "视频笔记引擎设置" })).toBeInTheDocument();
  expect(screen.getByText("模型供应商")).toBeInTheDocument();
  expect(screen.getByText("下载 Cookie")).toBeInTheDocument();
  expect(screen.getByText("运行目录")).toBeInTheDocument();
});

it("never renders a provider api key returned by a mock response", async () => {
  render(<VideoNotesSettingsPage navigate={vi.fn()} />);
  expect(await screen.findByText("OpenAI")).toBeInTheDocument();
  expect(screen.queryByText("sk-secret")).not.toBeInTheDocument();
});
```

- [ ] **Step 2: Run the UI tests to verify the page is absent**

Run: `npm --prefix agent_console/frontend test -- --run src/features/video-notes/VideoNotesSettingsPage.test.tsx`

Expected: FAIL because the component and route do not exist.

- [ ] **Step 3: Implement the page sections**

Implement one page with five sections: engine health (bundled/external mode, backend status, FFmpeg and dependency result), providers (add/edit/delete/test with masked key), models (add/delete and enabled provider), downloader cookies (per-platform masked input and save), and runtime paths (data root plus restart-required notice). Use the existing `Button`, `IconButton`, toast context, loading and error patterns. A failed request resets its pending state in `finally` so the dialog cannot remain stuck.

- [ ] **Step 4: Wire routing and entry points**

Add `{ name: "video-notes-settings" }` to `AppRoute`, map `/video-notes/settings`, lazy-load the settings page in `App.tsx`, and add a compact “引擎设置” button in `VideoNotesPage` linking to the route. Keep the existing compatibility link available for un-migrated BiliNote pages.

- [ ] **Step 5: Add responsive styling and run frontend tests**

Reuse the workbench visual tokens and keep the paper-style note surface unchanged. Add a two-column desktop settings grid that collapses to one column below 900px; secret inputs stay within their card and never widen the page. Run:

```bash
npm --prefix agent_console/frontend test -- --run src/features/video-notes/VideoNotesSettingsPage.test.tsx
npm --prefix agent_console/frontend run typecheck
npm --prefix agent_console/frontend run build
```

Expected: PASS for tests, typecheck and production build.

- [ ] **Step 6: Commit the workbench settings page**

```bash
git add agent_console/frontend/src/features/video-notes/VideoNotesSettingsPage.tsx agent_console/frontend/src/features/video-notes/VideoNotesSettingsPage.test.tsx agent_console/frontend/src/App.tsx agent_console/frontend/src/lib/router.ts agent_console/frontend/src/features/video-notes/VideoNotesPage.tsx agent_console/frontend/src/styles.css
git commit -m "feat: add integrated video notes settings page"
```

### Task 6: Preserve data, document migration, and run end-to-end checks

**Files:**
- Modify: `docs/video-notes-migration.md`
- Modify: `README.md`
- Modify: `README.zh-CN.md`
- Create: `tests/agent_console/test_bilinote_embedded_smoke.py`
- Modify: `.gitignore`

**Interfaces:**
- A fresh clone uses bundled mode by default; an existing installation can set `CLIDECK_BILINOTE_ROOT` and `CLIDECK_BILINOTE_DATA_ROOT` without conversion.
- Documentation gives exact Windows and Unix startup commands and identifies the user data directory.

- [ ] **Step 1: Write the smoke-test contract**

```python
import os
from pathlib import Path

import pytest

from agent_console.bilinote import BiliNoteBridge


@pytest.mark.integration
def test_bundled_backend_health_and_note_reuse(tmp_path: Path):
    if os.environ.get("RUN_BILINOTE_INTEGRATION") != "1":
        pytest.skip("set RUN_BILINOTE_INTEGRATION=1 to run the real bundled backend")
    bridge = BiliNoteBridge.from_environment({"CLIDECK_BILINOTE_DATA_ROOT": str(tmp_path / "data")})
    try:
        report = bridge.start_engine()
        assert report["runtime_mode"] == "bundled"
        assert report["engine_available"] is True
        assert bridge.note_output_dir() == (tmp_path / "data" / "note_results").resolve()
    finally:
        bridge.stop_engine()
```

- [ ] **Step 2: Run the smoke test in unit mode**

Run: `python -m pytest tests/agent_console/test_bilinote_embedded_smoke.py -q`

Expected: PASS with the real-backend test skipped unless `RUN_BILINOTE_INTEGRATION=1` is explicitly provided.

- [ ] **Step 3: Harden ignore rules**

Add rules for `requirements`-managed local data and BiliNote runtime output without ignoring the vendored source:

```gitignore
agent_console/vendor/bilinote_backend/.env
agent_console/vendor/bilinote_backend/data/
agent_console/vendor/bilinote_backend/uploads/
agent_console/vendor/bilinote_backend/logs/
agent_console/vendor/bilinote_backend/note_results/
requirements-bilinote.local.txt
```

Confirm `git status --short --ignored` shows runtime directories ignored and the source/notice files tracked.

- [ ] **Step 4: Update migration and release documentation**

Document the default bundled mode, the two environment overrides, the data-root layout, one-time dependency installation, model/Cookie settings path, restart requirement after runtime path changes, and the explicit fallback to an external BiliNote checkout. Add a “Third-party licenses” section linking to `THIRD_PARTY_NOTICES.md` and state that API keys and downloaded media remain local.

- [ ] **Step 5: Run the complete verification suite**

Run:

```bash
python -m pytest tests/agent_console/test_bilinote_vendor.py tests/agent_console/test_bilinote.py tests/agent_console/test_bilinote_settings.py tests/agent_console/test_video_learning.py tests/agent_console/test_server.py -q
npm --prefix agent_console/frontend test -- --run
npm --prefix agent_console/frontend run typecheck
npm --prefix agent_console/frontend run build
```

Expected: all selected Python tests pass, all frontend tests pass, typecheck succeeds, and the production bundle builds without including runtime data or secrets.

- [ ] **Step 6: Commit documentation and final checks**

```bash
git add docs/video-notes-migration.md README.md README.zh-CN.md .gitignore tests/agent_console/test_bilinote_embedded_smoke.py
git commit -m "docs: document bundled BiliNote workflow"
git status --short --branch
```

The final status may still show pre-existing unrelated worktree changes; do not reset or clean them. Only the commits listed in this plan should contain the embedded BiliNote implementation.
