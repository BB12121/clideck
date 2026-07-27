# Unified Enter-to-Send Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make every CliDeck conversational textarea send with plain Enter through its existing Send button while preserving Shift+Enter for newlines.

**Architecture:** Add one delegated document-level keydown handler in the existing static page. It maps only known conversational textareas to their existing Send buttons, validates composition/modifier/input/control state, and clicks the button; it never calls an API or send function directly. Replace the existing session-only direct-send keydown handler so there is one path and no double-send risk.

**Tech Stack:** Static HTML, vanilla JavaScript, Python `unittest`/pytest static HTML assertions.

## Global Constraints

- `Enter` sends only for unmodified, non-composing input.
- `Shift+Enter` keeps the current textarea newline behavior.
- Empty, disabled, hidden, missing, or interrupt-state send controls never send.
- Non-conversational multiline fields remain unchanged.
- Preserve all existing click handlers and backend APIs.

---

### Task 1: Lock the keyboard contract in static UI tests

**Files:**
- Modify: `tests/agent_console/test_static_ui.py`

**Interfaces:**
- Tests inspect `agent_console/static/index.html` as UTF-8 text.
- The implementation must expose one delegated keydown handler and the concrete input-to-button mappings described below.

- [ ] **Step 1: Write failing assertions**

Add a test that requires the HTML to contain the unified handler contract:

```python
def test_conversation_textareas_use_existing_send_buttons_for_enter(self):
    html = STATIC_HTML.read_text(encoding="utf-8")

    self.assertIn("event.isComposing", html)
    self.assertIn("event.keyCode === 229", html)
    self.assertIn('event.key === "Enter"', html)
    self.assertIn('event.shiftKey || event.ctrlKey || event.altKey || event.metaKey', html)
    self.assertIn("#research-project-message", html)
    self.assertIn("#research-project-send", html)
    self.assertIn("#research-chat-input", html)
    self.assertIn("[data-research-send-chat]", html)
    self.assertIn('inputAttribute: "data-screen-input"', html)
    self.assertIn('buttonAttribute: "data-screen-send"', html)
    self.assertIn('inputAttribute: "data-local-input"', html)
    self.assertIn('buttonAttribute: "data-local-send"', html)
    self.assertIn("data-session-screen-input", html)
    self.assertIn("data-session-screen-send", html)
    self.assertIn("data-session-local-input", html)
    self.assertIn("data-session-local-send", html)
    self.assertIn("data-session-local-codex-input", html)
    self.assertIn("data-session-local-codex-send", html)
    self.assertIn("button.click()", html)
    self.assertNotIn("sendFromSessionTextarea(target);", html)
```

- [ ] **Step 2: Run the focused test and verify it fails**

Run: `pytest -q tests/agent_console/test_static_ui.py -k conversation_textareas_use_existing_send_buttons`

Expected: FAIL because the current HTML has no Research Terminal keydown route and still directly calls `sendFromSessionTextarea(target)`.

### Task 2: Implement one delegated Enter-to-send route

**Files:**
- Modify: `agent_console/static/index.html:around the existing session keydown handler`

**Interfaces:**
- Add `conversationSendButtonForInput(target)` returning the existing button element or `null`.
- Add `handleConversationEnter(event)` returning without side effects unless the event is a valid send request.
- Keep the existing click listener and all send functions unchanged.

- [ ] **Step 1: Implement the input/button resolver**

Use fixed selectors for the two Research Terminal composers and the matching data attributes for dynamic session composers. Resolve dynamic buttons in the same composer container. Do not use a generic `textarea` selector.

- [ ] **Step 2: Implement the delegated keydown guard**

The handler must return for non-mapped inputs, non-Enter keys, Shift/Ctrl/Alt/Meta modifiers, `event.isComposing`, `event.keyCode === 229`, disabled targets, blank trimmed values, missing/hidden/disabled buttons, and active interrupt states. For a valid request, call `event.preventDefault()` and `button.click()`.

- [ ] **Step 3: Replace the old session direct-send keydown listener**

Remove the session-page listener that calls `sendFromSessionTextarea(target)` directly. Register the unified handler on `document` once so it also covers the Research Terminal composers and dynamically rendered session details.

- [ ] **Step 4: Run the focused static test**

Run: `pytest -q tests/agent_console/test_static_ui.py -k conversation_textareas_use_existing_send_buttons`

Expected: PASS.

- [ ] **Step 5: Run the complete suite and static diff checks**

Run: `pytest -q` and `git diff --check`.

Expected: all tests pass and `git diff --check` reports no whitespace errors.

- [ ] **Step 6: Verify the running local page**

Reload `http://127.0.0.1:7880/agent-console/`, inspect the Research Terminal and a session composer, and verify Enter invokes the existing send action while Shift+Enter inserts a newline. Do not submit a real remote experiment during this check.
