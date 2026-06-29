# Research Project Chat Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Research Terminal Beta feel like a Codex-style project conversation that creates and updates ARIS research plans, while reusing the existing server, shard, dispatch, collect, and summary backend.

**Architecture:** Add one backend wrapper endpoint for project chat that creates or updates a Research Run, appends conversation messages, and returns a plan preview without dispatching. Reshape the static beta UI so the project chat is the primary workflow and the server/run controls become a compact operations area. Keep all existing research persistence and dispatch APIs intact.

**Tech Stack:** FastAPI, Python dataclasses and JSON state files, existing static HTML/CSS/JS, Python `unittest`.

## Global Constraints

- Keep `Research Terminal Beta` as a separate test entry.
- Default view is a project chat canvas.
- Project chat may create runs and previews.
- Project chat must not dispatch shards automatically.
- Dispatch continues to use existing approval and permission gates.
- Full-access Codex remains opt-in through server config and existing policy.
- Artifact collection remains whitelist-based.
- No LLM planner process inside the CliDeck server.
- No automatic remote workspace sync.
- No natural-language command parser for dispatch in this first pass.
- Do not replace ordinary CliDeck Hosts or session pages.
- Do not discard the existing untracked `tests/agent_console/test_start_scripts.py` file.

---

### Task 1: Backend Project Chat Endpoint

**Files:**
- Modify: `agent_console/research.py`
- Modify: `agent_console/server.py`
- Modify: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes: `research_run_from_payload`, `save_research_run`, `append_research_message`, `build_research_plan_preview`, `load_research_servers`, `load_research_messages`, `load_research_shards`
- Produces:
  - `research_project_run_from_chat_payload(payload: dict[str, Any]) -> ResearchRun`
  - `POST /api/research/projects/chat`

- [ ] **Step 1: Add failing server tests**

Add these tests to `AgentConsoleServerTests` in `tests/agent_console/test_server.py` near the existing research tests:

```python
    def test_research_project_chat_creates_run_and_preview_without_dispatch(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post(
                "/api/research/servers",
                json={
                    "id": "gpu-a",
                    "label": "GPU A",
                    "ssh": "alice@gpu-a",
                    "remote_cwd": "/repo",
                    "tags": ["idea", "experiment"],
                },
            )
            with patch.object(server, "start_ssh_screen_session") as start:
                response = client.post(
                    "/api/research/projects/chat",
                    json={
                        "project_id": "current",
                        "title": "Compression project",
                        "message": "Explore this project toward LLM inference compression.",
                        "permission_profile": "ask_before_dispatch",
                    },
                )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["project"]["id"], "current")
        self.assertEqual(data["project"]["active_run_id"], data["run"]["id"])
        self.assertIn("LLM inference compression", data["run"]["objective"])
        self.assertEqual(data["messages"][0]["role"], "user")
        self.assertEqual(len(data["preview"]["shards"]), 3)
        self.assertEqual(data["shards"], [])
        start.assert_not_called()

    def test_research_project_chat_appends_to_existing_run(self):
        from agent_console import server

        with tempfile.TemporaryDirectory() as tmp:
            app = server.create_app()
            app.state.agent_console.research_servers_path = Path(tmp) / "servers.json"
            app.state.agent_console.research_state_path = Path(tmp) / "state.json"
            app.state.agent_console.research_runs_dir = Path(tmp) / "runs"
            client = TestClient(app)
            client.post("/api/research/runs", json={"id": "rt-existing", "title": "Existing", "objective": "Explore"})
            first = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": "rt-existing", "message": "Add a systems direction."},
            )
            second = client.post(
                "/api/research/projects/chat",
                json={"project_id": "current", "run_id": "rt-existing", "message": "Also consider algorithm compression."},
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["run"]["id"], "rt-existing")
        self.assertEqual([row["role"] for row in second.json()["messages"]], ["user", "assistant", "user", "assistant"])
        self.assertIn("algorithm compression", second.json()["messages"][2]["text"])
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_creates_run_and_preview_without_dispatch tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_appends_to_existing_run -v
```

Expected: FAIL with 404 or missing helper because `/api/research/projects/chat` does not exist.

- [ ] **Step 3: Add ResearchRun helper**

Add this function to `agent_console/research.py` near `research_run_from_payload`:

```python
def research_project_run_from_chat_payload(payload: dict[str, Any]) -> ResearchRun:
    message = _required_text(payload.get("message"), "message")
    title = _text(payload.get("title"), "Research Project")
    return research_run_from_payload(
        {
            "id": payload.get("run_id") or payload.get("id"),
            "title": title,
            "objective": message,
            "permission_profile": payload.get("permission_profile", "ask_before_dispatch"),
        }
    )
```

- [ ] **Step 4: Add server import and endpoint**

In `agent_console/server.py`, add `research_project_run_from_chat_payload` to the existing `agent_console.research` import.

Add this route inside `create_app()` after `api_research_chat`:

```python
    @app.post("/api/research/projects/chat")
    def api_research_project_chat(payload: dict[str, Any] = Body(...)) -> dict:
        project_id = _payload_optional_text(payload, "project_id") or "current"
        run_id = _payload_optional_text(payload, "run_id")
        message = _screen_input_text({"text": payload.get("message")})
        if run_id:
            run = _research_run_or_404(app, run_id)
        else:
            try:
                run = save_research_run(research_project_run_from_chat_payload(payload), _research_state_path(app))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            append_research_message(run.id, "user", message, _research_runs_dir(app))
            preview = build_research_plan_preview(run, load_research_servers(_research_servers_path(app)), _aris_inventory())
            append_research_message(
                run.id,
                "assistant",
                f"Updated the project research plan with {len(preview['shards'])} ARIS shards. Review the preview before dispatch.",
                _research_runs_dir(app),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "project": {
                "id": project_id,
                "title": _payload_optional_text(payload, "title") or run.title,
                "active_run_id": run.id,
            },
            "run": run.to_dict(),
            "messages": load_research_messages(run.id, _research_runs_dir(app)),
            "preview": preview,
            "shards": [shard.to_dict() for shard in load_research_shards(run.id, _research_state_path(app))],
        }
```

- [ ] **Step 5: Run backend tests**

Run:

```bash
python -m unittest tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_creates_run_and_preview_without_dispatch tests.agent_console.test_server.AgentConsoleServerTests.test_research_project_chat_appends_to_existing_run -v
```

Expected: PASS.

- [ ] **Step 6: Commit**

Run:

```bash
git add agent_console/research.py agent_console/server.py tests/agent_console/test_server.py
git commit -m "feat: add research project chat api"
```

---

### Task 2: Project Chat Static UI

**Files:**
- Modify: `agent_console/static/index.html`
- Modify: `tests/agent_console/test_static_ui.py`
- Modify: `tests/agent_console/test_server.py`

**Interfaces:**
- Consumes: `POST /api/research/projects/chat`
- Produces static markers and JS:
  - `id="research-project-chat"`
  - `id="research-project-message"`
  - `data-research-project-send`
  - `data-research-operations-toggle`
  - `function sendResearchProjectMessage`
  - `function renderResearchProjectHeader`

- [ ] **Step 1: Add failing static UI test**

Add this test to `StaticUiTests` in `tests/agent_console/test_static_ui.py`:

```python
    def test_research_project_chat_is_primary_beta_workflow(self):
        html = STATIC_HTML.read_text(encoding="utf-8")

        self.assertIn('id="research-project-chat"', html)
        self.assertIn('id="research-project-message"', html)
        self.assertIn("Describe where to push this research project next", html)
        self.assertIn("data-research-project-send", html)
        self.assertIn("data-research-operations-toggle", html)
        self.assertIn("function sendResearchProjectMessage", html)
        self.assertIn("function renderResearchProjectHeader", html)
        self.assertIn('"/api/research/projects/chat"', html)
```

Add these assertions to `test_static_refresh_button_uses_force_refresh_under_agent_console_mount` in `tests/agent_console/test_server.py`:

```python
        self.assertIn('id="research-project-chat"', html)
        self.assertIn("function sendResearchProjectMessage", html)
        self.assertIn('"/api/research/projects/chat"', html)
```

- [ ] **Step 2: Run tests to verify they fail**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui.StaticUiTests.test_research_project_chat_is_primary_beta_workflow tests.agent_console.test_server.AgentConsoleServerTests.test_static_refresh_button_uses_force_refresh_under_agent_console_mount -v
```

Expected: FAIL because project chat markers and function are absent.

- [ ] **Step 3: Add state and DOM refs**

In `agent_console/static/index.html`, add these fields to the existing `state` object after `researchStatus`:

```javascript
      researchProjectId: "current",
      researchProjectTitle: "Current workspace research",
      researchProjectMessage: "",
      researchOperationsOpen: false,
```

Add these fields to `els`:

```javascript
      researchProjectChat: document.getElementById("research-project-chat"),
      researchProjectMessage: document.getElementById("research-project-message"),
      researchProjectHeader: document.getElementById("research-project-header"),
```

- [ ] **Step 4: Reshape Research Terminal HTML**

Inside `<section id="research-terminal" ...>`, add this block immediately after the panel head:

```html
      <section id="research-project-chat" class="research-pane">
        <div id="research-project-header" class="research-project-header"></div>
        <div id="research-run-chat" class="chat-transcript"></div>
        <textarea class="field" id="research-project-message" placeholder="Describe where to push this research project next"></textarea>
        <div class="button-row">
          <button class="button" type="button" data-research-project-send>Send</button>
          <button class="button compact" type="button" data-research-operations-toggle>Operations</button>
        </div>
      </section>
```

Keep the existing `id="research-run-chat"` only in this new project chat block. Remove the older duplicate `id="research-run-chat"` div from the manual Run Chat panel or change it to a non-id element.

Wrap the existing research server form and manual run controls in:

```html
      <div id="research-operations" class="research-operations" hidden>
        ...existing server and manual run controls...
      </div>
```

- [ ] **Step 5: Add CSS**

Add this CSS near existing research styles:

```css
    .research-project-header {
      display: grid;
      gap: 4px;
      margin-bottom: 10px;
    }

    .research-project-title {
      font-size: 16px;
      font-weight: 700;
    }

    .research-operations {
      margin-top: 14px;
    }
```

- [ ] **Step 6: Add render and send functions**

Add these functions before `renderResearchTerminal()`:

```javascript
    function renderResearchProjectHeader() {
      if (!els.researchProjectHeader) return;
      const activeRun = state.researchActiveRun;
      els.researchProjectHeader.innerHTML = `
        <div class="research-project-title">${escapeHtml(state.researchProjectTitle || "Current workspace research")}</div>
        <div class="muted">${escapeHtml(activeRun ? `Active run: ${activeRun.id}` : "Start by describing the direction you want ARIS to explore.")}</div>
      `;
    }

    async function sendResearchProjectMessage() {
      const input = els.researchProjectMessage;
      const message = input ? input.value : "";
      if (!message.trim()) {
        state.researchStatus = "Type a research direction first.";
        renderResearchTerminal();
        return;
      }
      try {
        const response = await fetch(apiUrl(false, "/api/research/projects/chat"), {
          method: "POST",
          headers: { "Accept": "application/json", "Content-Type": "application/json" },
          body: JSON.stringify({
            project_id: state.researchProjectId || "current",
            run_id: state.researchActiveRunId || "",
            title: state.researchProjectTitle || "Current workspace research",
            message,
            permission_profile: document.getElementById("research-run-permission").value,
          }),
        });
        const data = await parseResearchJsonResponse(response);
        if (input) input.value = "";
        state.researchProjectId = data.project && data.project.id ? data.project.id : "current";
        state.researchProjectTitle = data.project && data.project.title ? data.project.title : state.researchProjectTitle;
        state.researchActiveRunId = data.run.id;
        state.researchActiveRun = data.run;
        state.researchMessages = data.messages || [];
        state.researchPreview = data.preview || null;
        state.researchShards = data.shards || [];
        state.researchStatus = "Project plan updated.";
      } catch (error) {
        state.researchStatus = error.message;
      }
      renderResearchTerminal();
    }
```

Update `renderResearchTerminal()` to call `renderResearchProjectHeader()` and set operations visibility:

```javascript
      renderResearchProjectHeader();
      const operations = document.getElementById("research-operations");
      if (operations) operations.hidden = !state.researchOperationsOpen;
```

- [ ] **Step 7: Wire events**

Inside the existing `els.researchTerminal.addEventListener("click", ...)` handler, add:

```javascript
        if (event.target.closest("[data-research-project-send]")) {
          sendResearchProjectMessage();
          return;
        }
        if (event.target.closest("[data-research-operations-toggle]")) {
          state.researchOperationsOpen = !state.researchOperationsOpen;
          renderResearchTerminal();
          return;
        }
```

Add an input listener after the click listener:

```javascript
      els.researchTerminal.addEventListener("input", (event) => {
        const projectMessage = event.target.closest("#research-project-message");
        if (projectMessage) {
          state.researchProjectMessage = projectMessage.value;
        }
      });
```

- [ ] **Step 8: Run static tests**

Run:

```bash
python -m unittest tests.agent_console.test_static_ui tests.agent_console.test_server.AgentConsoleServerTests.test_static_refresh_button_uses_force_refresh_under_agent_console_mount -v
```

Expected: PASS.

- [ ] **Step 9: Commit**

Run:

```bash
git add agent_console/static/index.html tests/agent_console/test_static_ui.py tests/agent_console/test_server.py
git commit -m "feat: make research terminal project-chat first"
```

---

### Task 3: Verification

**Files:**
- Modify only if verification reveals a concrete defect in files changed by Tasks 1-2.

**Interfaces:**
- Consumes all prior tasks.
- Produces verified branch state.

- [ ] **Step 1: Run focused research tests**

Run:

```bash
python -m unittest tests.agent_console.test_research tests.agent_console.test_server tests.agent_console.test_static_ui -v
```

Expected: PASS.

- [ ] **Step 2: Run full Python test suite**

Run:

```bash
python -m unittest discover -s tests/agent_console -v
```

Expected: PASS.

- [ ] **Step 3: Run Python compile smoke test in PowerShell**

Run:

```powershell
$files = @('app.py') + (Get-ChildItem agent_console -Filter *.py).FullName + (Get-ChildItem agent_console\collectors -Filter *.py).FullName; python -m py_compile @files
```

Expected: no output and exit code 0.

- [ ] **Step 4: Run mobile checks**

Run:

```bash
npm test
npm run typecheck
```

from `mobile/`.

Expected: Vitest 48 tests pass and TypeScript exits 0.

- [ ] **Step 5: Inspect git state**

Run:

```bash
git status --short --branch
git log --oneline -8
```

Expected: only the pre-existing untracked `tests/agent_console/test_start_scripts.py` remains outside commits.

- [ ] **Step 6: Commit fixes if any**

Only if verification required code changes:

```bash
git add <changed files>
git commit -m "fix: stabilize research project chat mode"
```
