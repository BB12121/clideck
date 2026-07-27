# Intelligent Research Resource Binding Design

## Goal

Let the ARIS Manager automatically match each research project to existing code, datasets, and environments on every configured server. Local datasets are optional and normally absent. High-confidence matches proceed without interrupting the conversation; ambiguous matches become a normal inline question.

## Prior Art And Local Direction

The design keeps the useful separation seen in SkyPilot between workdirs, storage mounts, setup, and run commands, and the Ray Jobs rule that runtime preparation precedes execution. CliDeck adds persistent conversational memory and Codex adjudication across dynamic SSH servers. It does not require Kubernetes, Docker, shared storage, or Git.

## Architecture

Use a hybrid matcher. Deterministic code builds a bounded, auditable candidate packet from the local project, active code snapshot, dataset plans, conversation intent, server inventory, and previous bindings. The ARIS Manager may select candidates from that packet, but cannot invent paths. Deterministic validation then accepts a high-confidence decision or creates a pending confirmation action.

Persist one latest `ProjectServerBinding` per project and server. A binding contains:

- selected remote code path and mode: `reuse_existing`, `managed_deploy`, or `inspect_needed`;
- zero or more dataset bindings, each with a server path or `download_required` state;
- selected environment path and kind;
- confidence, evidence, decision source, status, inventory revision, binding version, and update time;
- no credentials, dataset contents, or local dataset requirement.

Bindings are project metadata. Creating or updating them does not modify a server. Read-only validation may run automatically. Uploading code, installing environments, downloading data, or running experiments continues to use the existing permission policy.

## Matching Inputs

### Code

Code matching uses the local project title and folder basename, Git remote and commit when available, managed manifest metadata, code markers, existing `.clideck-workspaces` identity, and remote directory basename. Exact managed snapshot identity or exact Git identity is authoritative. Exact normalized project names with compatible markers are strong but require read-only fingerprint inspection before reuse.

The original local folder and any user-owned remote folder are never overwritten. If reuse cannot be established, preparation deploys the active snapshot into the create-only versioned path `.clideck-workspaces/<project>/snapshots/<snapshot-id>`. Every parent and snapshot directory carries a CliDeck ownership manifest with project and snapshot identity. An existing path without a valid matching ownership manifest is never removed or replaced. Upload uses a sibling staging directory, verifies the archive, atomically promotes it only when the versioned target is absent, and reuses an existing target only when its ownership and archive hash match.

### Datasets

Datasets do not need to exist locally. Matching uses dataset plan labels, source identifiers, paper/project context, expected dataset names, target-path hints, and remote dataset candidates. A remote path may be selected when the semantic match is clear. If no suitable path exists, the binding records the accepted planned state `download_required` with the declared server-side target and materialization command. This is distinct from dataset readiness and is not a binding failure. Dataset paths stay outside code workspaces and managed archives.

This slice only selects existing paths or records `download_required`; it does not add a new downloader. Existing preparation may materialize a declared dataset plan only after permission checks. Before materialization, the preparation layer canonicalizes the target beneath a configured or explicitly approved data root, rejects symlink traversal, and downloads into a create-only staging path. Atomic promotion is allowed only when the final target is absent. Reuse is allowed only when a CliDeck dataset ownership manifest has matching source provenance and declared checksum. Any existing mismatched target, whether owned or unowned, is preserved and requires a new target or explicit user choice.

Successful materialization changes the dataset item from `download_required` to `existing`, records provenance and checksum evidence, refreshes inventory, and creates a new binding version referencing that inventory revision. Failure leaves the item `download_required`, updates dataset readiness and error evidence, and does not make code or environment binding stale.

### Environments

Environment matching uses project name, dependency metadata, server `env_setup`, environment names, Python version, and CUDA availability. Existing Conda or Python environments are preferred. Environment installation remains a separate preparation action.

## Confidence And Conversation

The deterministic scorer produces ranked candidates and evidence. The ARIS Manager returns only candidate IDs plus concise reasons. A decision is automatically accepted when selected existing resources exist in the referenced inventory revision, planned datasets are explicitly `download_required`, no contradiction is present, the confidence is high, and the winner has a clear margin over alternatives.

Ambiguous cases create a `confirm_resource_binding` action shown inline in the primary project chat. The question includes the best choices and an option to deploy/download instead. The user never needs to open the operations panel. A user reply or confirmation updates the same persistent binding and the ARIS gate can continue.

Purely local ranking and metadata binding may be automatic under every permission profile. Remote inventory and fingerprint inspection are read-only SSH operations and follow the existing `probe_resources` permission decision. Deployment, downloads, environment changes, and execution remain separate server writes governed by the effective project/server permission profile and hard confirmations. No profile that blocks remote access is bypassed by binding.

## State Machine

Binding statuses are `needs_inventory`, `needs_inspection`, `needs_confirmation`, `accepted`, `stale`, and `failed`. Dataset item states are `existing`, `download_required`, and `unavailable`; `download_required` may belong to an accepted binding.

- No usable inventory creates `needs_inventory`.
- Ranked but unverified code reuse creates `needs_inspection`; deterministic fingerprint inspection transitions to `accepted` or `needs_confirmation`.
- A high-confidence managed deployment choice or validated code fingerprint may transition to `accepted`. An exact identity means the current deterministic fingerprint already matches a Git remote and commit or a CliDeck content hash; name equality is never exact identity.
- Ties, contradictions, or a low confidence margin create `needs_confirmation` and one versioned pending action.
- User selection transitions `needs_confirmation` to `accepted` only when the action inventory revision and binding version still match. Otherwise confirmation returns a stale conflict and recomputes.
- Inventory refresh recomputes nonterminal bindings. An accepted binding becomes `stale` when its selected path disappears, identity changes, or configured SSH target changes.
- Probe or validation errors create `failed`; retry starts from the latest inventory.
- Superseded pending actions are marked cancelled when a new binding version is persisted.

Code modes are `reuse_existing`, `managed_deploy`, and `inspect_needed`. `reuse_existing` is prohibited until deterministic fingerprint validation succeeds. A code fingerprint contains canonical path, Git remote and commit when present, CliDeck manifest content hash when present, bounded marker-file hashes, and observed modification metadata. Compatible names alone rank a candidate but cannot validate reuse.

Mode-specific preparation preconditions are distinct. `reuse_existing` requires a fresh matching fingerprint at the selected path. `managed_deploy` requires the versioned target to be absent or already have a matching CliDeck ownership manifest and archive hash, its managed parent to be owned by the same project, and the active local snapshot ID and hash to match the binding. After create-only deployment, CliDeck fingerprints the deployed target before execution. `inspect_needed` can never prepare or execute.

## Data Flow

1. Inventory discovery persists current code, dataset, and environment candidates with an `inventory_revision`, derived from stable candidate identities, plus a verified server identity. Server identity combines the configured server ID, normalized SSH target, SSH host-key SHA-256 fingerprint, and a persisted CliDeck instance UUID stored in a read-only-readable server metadata location after the first explicitly permitted setup. Before that UUID exists, the host key is authoritative and identity confidence is marked partial.
2. CliDeck builds a project-server candidate packet without scanning new paths.
3. Deterministic scoring ranks exact identities, normalized names, marker compatibility, dataset labels, and environment names.
4. The ARIS Manager receives the packet in project memory and may select only listed candidates.
5. Deterministic validation saves an accepted binding or creates `confirm_resource_binding`.
6. Server inspection revalidates the SSH target identity, inventory revision, canonical selected paths, and code fingerprint immediately before use, then inspects selected code and dataset paths read-only.
7. Preparation reuses a validated path or deploys to the managed CliDeck path; missing datasets are downloaded only through declared plans and permissions.
8. Readiness, setup reports, and later inventory refreshes update binding evidence without deleting history events.

## Failure And Staleness

- Missing or expired inventory yields `needs_inventory`, not an empty binding. Inventory TTL defaults to five minutes for automatic acceptance; older inventory may be displayed but cannot authorize reuse.
- A selected path absent from the latest inventory is rejected.
- Equal or conflicting candidates yield `needs_confirmation`.
- A newer inventory marks bindings stale when selected paths disappear, identities change, the configured SSH target changes, the SSH host key changes, or the server instance UUID changes. Inspection, preparation, and execution verify host key before any remote command and perform immediate identity and path revalidation to close the inventory-to-use race.
- Codex output with invented paths, invalid candidate IDs, or malformed confidence is ignored and falls back to deterministic recommendations.
- Download failures affect dataset readiness, not code binding.
- No local dataset is never itself an error.

## API And UI

Add project-scoped endpoints to list and recompute bindings. Include binding summaries and candidate packets in project memory and the ARIS Manager context. Extend the existing compact server inventory row with the selected code, dataset, and environment plus confidence/status. Keep it visible in simple mode.

- `GET /api/research/projects/{project_id}/bindings` returns bindings, current candidate packets, and inventory revisions.
- `POST /api/research/projects/{project_id}/bindings/recompute` accepts optional `server_ids`, `expected_inventory_revisions`, and an `idempotency_key`; it returns accepted bindings and versioned pending actions. Reusing an idempotency key returns the original result.
- Resource confirmation uses the existing project-action confirmation endpoint with `candidate_ids`, `expected_binding_version`, and `expected_inventory_revision`. A mismatch returns HTTP 409 and a recomputed packet.
- Cancelling or superseding a resource-binding action leaves the binding in `needs_confirmation` or moves it to the recomputed state; it never prepares a server.
- Prepare requires an `accepted` binding and matching binding version and inventory revision. It applies the mode-specific preconditions above: fresh path fingerprint for `reuse_existing`, or ownership/absence/snapshot checks followed by create-only deployment and post-deploy fingerprinting for `managed_deploy`. Otherwise it returns HTTP 409 without dispatching a shard.

Binding versions increase monotonically per project and server. Writes use optimistic concurrency against `expected_binding_version`. Candidate IDs are opaque deterministic IDs scoped to one inventory revision. The ARIS Manager never submits raw resource paths.

The main chat renders any `confirm_resource_binding` pending action with explicit choices. Full mode may expose evidence details, but manual data-entry fields are not required for the normal flow.

## Testing

- Model tests cover persistence, backward-compatible state, staleness, and no-local-dataset behavior.
- Matcher tests cover exact identity, normalized project names, ambiguous ties, dataset download fallback, and environment ranking.
- API tests cover recomputation, accepted binding, inline confirmation, invalid Codex selections, and prepare using a validated existing path.
- Prompt tests verify the ARIS Manager receives bounded candidate IDs and cannot return arbitrary paths.
- Static UI tests verify compact binding status and primary-chat confirmation in simple mode.
- Run the complete Python suite, JavaScript parse check, and a temporary no-Git/no-local-data smoke test in normal verification. A real-server match against `bb12121` is an opt-in manual smoke check, uses only the bounded read-only probe, is excluded from CI, and compares before and after inventory evidence to ensure no filesystem or environment mutation.

## Non-Goals For This Slice

- Bidirectional source merge or automatic overwrite of user-owned remote code.
- Copying datasets to the local machine or into code snapshots.
- Arbitrary whole-disk semantic search beyond the bounded inventory.
- Automatic environment installation outside the existing preparation and permission flow.
