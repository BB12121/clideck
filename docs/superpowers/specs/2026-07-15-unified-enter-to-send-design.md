# Unified Enter-to-Send Design

## Goal

Make every conversational textarea in CliDeck follow one keyboard contract:

- `Enter` uses the same send path as clicking the textarea's existing Send button.
- `Shift+Enter` inserts a newline.
- IME composition, blank input, disabled send controls, and active response/interrupt states do not send.

## Scope

The behavior covers:

- the Research Terminal project controller composer;
- the Research Terminal advanced/manual chat composer;
- remote screen session composers;
- local tmux session composers;
- local Codex session composers.

Configuration, dataset, objective, notes, and other multiline textareas keep their existing newline behavior.

## Design

Add one delegated `keydown` handler at the document level. It recognizes only these input-to-button mappings:

| Conversational textarea | Existing send button |
| --- | --- |
| `#research-project-message` | `#research-project-send` |
| `#research-chat-input` | `[data-research-send-chat]` |
| `[data-screen-input]` | sibling `[data-screen-send]` in the same composer |
| `[data-local-input]` | sibling `[data-local-send]` in the same composer |
| `[data-session-screen-input]` | sibling `[data-session-screen-send]` in the same composer |
| `[data-session-local-input]` | sibling `[data-session-local-send]` in the same composer |
| `[data-session-local-codex-input]` | sibling `[data-session-local-codex-send]` in the same composer |

No generic `textarea` selector is used, so configuration, dataset, objective, notes, and command fields are excluded by construction. Dynamic session buttons are resolved inside the textarea's nearest composer container and matched by the corresponding data attribute; the two fixed Research Terminal composers use their unique selectors.

The handler accepts only an unmodified Enter: `event.key === "Enter"`, `event.shiftKey === false`, `event.ctrlKey === false`, `event.altKey === false`, and `event.metaKey === false`. It ignores IME keydowns when `event.isComposing` is true or `event.keyCode === 229`. These two browser signals cover the composition Enter and the legacy trailing key event without introducing timing heuristics.

For a valid plain Enter, the handler prevents the default newline and clicks the mapped button only when the trimmed textarea value is non-empty and the send button exists, is visible (`hidden === false` and it is not inside a hidden ancestor), and is enabled. It never calls an API or send function directly. This preserves the existing click handlers, request serialization, loading states, input clearing, error handling, and send-to-interrupt transitions without introducing a second execution path.

The current composer invariants are explicit dependencies: the Research Terminal hides its Send button while the manager is active, and session composers replace their Send button with Interrupt while a send/response is active. The handler independently refuses hidden, disabled, or missing send buttons, so Enter does nothing and never targets Interrupt. The existing session-specific keydown path will be replaced by this delegated handler to avoid duplicate sends.

## Verification

Static UI tests will require the delegated handler, exact selector mapping, button-click reuse, and suppression for `Shift+Enter`, Ctrl/Alt/Meta modifiers, `event.isComposing`, `keyCode === 229`, blank input, disabled/hidden/missing send controls, and the active Interrupt state. Tests will also prove non-conversational textarea selectors are absent from the mapping and that the old direct-send keydown path is removed.

Browser verification on the running local app will cover Enter send and Shift+Enter newline in Research Terminal and a session composer, plus no-send checks for blank input, IME composition, disabled send, and active Interrupt state where the browser harness can create those states without launching remote work.
