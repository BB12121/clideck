# Research Manager Activity Indicator Design

## Goal

Make the research conversation visibly communicate whether the ARIS Manager is running, waiting for its structured plan to be reconciled, or waiting for a permission decision. The indicator must work in simple mode and disappear without creating a fake persisted chat message.

## Interaction

Render one transient assistant message at the bottom of the research chat when any manager activity is present.

- While a request is being submitted or the manager reports an active turn, show animated dots and `ARIS Manager is thinking...`.
- While manager status is `pending_reconcile`, show animated dots and `Waiting for the structured research plan...`.
- When unresolved manager approvals exist, replace the thinking treatment with `Waiting for your permission` and expose a button that switches to full view, reveals the existing manager approval panel, scrolls it into view, and focuses its first approval action.
- When none of these conditions apply, render no transient activity message.

The approval state has priority over reconcile and running states because it requires user action. `pending_reconcile` has priority over generic activity so the user can distinguish model execution from result reconciliation. When `manager.approvals` is an array it is authoritative, including when empty; the separate cached approval list is used only when `manager.approvals` is absent or malformed. The existing send-to-interrupt button behavior remains unchanged.

## Implementation

Add a small deterministic helper in the existing static frontend that derives a research-manager activity view model from the selected project, a project-scoped sending ID, a project-and-turn-scoped pending-reconcile marker, `state.researchArisManager`, and `state.researchManagerApprovals`. Extend `renderResearchRunChat()` to append the resulting transient assistant message after persisted messages. Set the sending ID before the request and clear it in `finally`; response writes remain guarded by the captured project ID so switching projects cannot show or apply another project's activity.

The pending-reconcile marker is a narrow frontend continuity mechanism, not a second research workflow state machine. Set it only when the chat response explicitly reports `pending_reconcile`, retaining its project ID and turn ID. Preserve it across statusless background refresh payloads for the same project. Clear it after a successful structured reconciliation, interruption, an explicit terminal/fallback/error manager result, or deletion/reset of that same project. Project switching merely hides another project's marker and cannot transfer it to the selected project.

Reuse the existing `thinking-dots` animation. Add scoped styles for the activity row, approval state, and action button, plus a `prefers-reduced-motion: reduce` rule that disables dot movement. Mark the stable activity container with `role="status"` and `aria-live="polite"`, hide decorative dots from assistive technology, and update its content only when the derived activity key changes so periodic rerenders are not repeatedly announced.

No backend schema, polling interval, or persisted message history change is required. The manager payload remains authoritative for active turns and approvals; the scoped continuity marker retains only an explicitly returned pending reconcile until one of its deterministic clearing conditions occurs. Existing background project refresh and reconciliation already rerender the research terminal and therefore update or remove the indicator. Missing manager data cannot create new activity.

## Failure Handling

Unknown or absent manager fields produce no new manager-derived activity. The project-scoped local submission ID still provides immediate feedback between clicking Send and receiving the first server response. Request failure, interruption, successful reconciliation, terminal manager state, and deletion/reset of the same project clear applicable local activity. Project switching hides activity owned by other projects without cancelling their controller work. A current empty `manager.approvals` array clears cached approval activity.

## Testing

- Static UI tests require the activity helper, running/reconcile/approval labels, project scoping, live-region semantics, approval navigation, and reduced-motion rule.
- A JavaScript behavior test executes the pure activity derivation helper against empty, sending, active, reconcile, approval, malformed approval, resolved, and project-switch cases and verifies precedence.
- JavaScript parsing verifies the inline script remains valid.
- The full Python suite protects existing research, desktop launch, and mobile/LAN behavior.
- Browser verification checks that sending creates a visible animated assistant row, permission waiting is visually distinct, and completion removes the row. It also verifies that the approval button switches simple view to full view, reveals and scrolls to the manager panel, focuses the first approval action, reduced-motion disables dot animation, and unchanged rerenders preserve the existing live region instead of re-announcing it.
