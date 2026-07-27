# Managed Workspace And Remote Inventory Design

## Goal

Allow a research project to progress when neither the local Windows folder nor the Linux server workspace is a Git repository. Keep datasets outside code snapshots and let Codex discover and maintain reusable server-side code, data, and environment resources.

## Design

CliDeck treats Git as an optional snapshot adapter. A Git workspace keeps the existing remote/commit flow. A non-Git workspace produces a managed snapshot containing a deterministic manifest and a compressed source archive. The original local folder is never initialized, committed, or overwritten by CliDeck.

Managed snapshots exclude infrastructure and large data by default: `.git`, virtual environments, caches, experiment outputs, checkpoints, and files above a configurable per-file limit. The manifest records included and excluded paths, sizes, hashes, and exclusion reasons so the snapshot remains auditable.

Each research server gains a persistent inventory snapshot. A bounded read-only SSH probe searches configured and conventional Linux roots for code markers, dataset-like directories, Python/Conda environments, CUDA, disks, and existing CliDeck workspaces. Search depth, result counts, and elapsed time are bounded.

When preparing a server from a managed snapshot, CliDeck uploads the archive and manifest through SSH/SFTP into a project-specific directory below the configured remote root, verifies the archive hash, and extracts it atomically. It does not require Git on the server. Dataset plans continue to point to independent Linux paths or download commands and are never packed into the code snapshot.

The first slice exposes discovered resources and deployment state in both simple and full research views. Automatic matching of an existing remote code candidate to a local manifest is conservative: exact manifest identity may be reused automatically; heuristic matches are suggestions and do not overwrite either side.

## Permissions

Read-only inventory probes are safe automatic actions. Uploading a new managed snapshot is allowed by `auto_safe_tasks` and higher profiles because it writes only under a CliDeck-managed project directory. Overwriting a user-owned remote directory, deleting resources, installing environments, and running custom dataset commands retain their existing confirmation rules.

## Data Flow

1. Inspect the selected local folder.
2. Use Git metadata when a valid commit and remote exist; otherwise create a managed manifest and archive.
3. Probe each enabled server and persist its inventory.
4. Match an exact existing managed snapshot or upload the archive to a project-specific Linux directory.
5. Keep dataset bindings separate and validate or download them on the server.
6. Run setup and smoke checks from the resolved remote code directory.
7. Collect only bounded artifacts and code-diff manifests; do not overwrite the original local folder.

## Failure Handling

- Snapshot creation reports excluded files and fails when the included archive exceeds the project limit.
- Inventory timeouts return partial results with warnings instead of marking a server offline.
- Upload uses a temporary path and only replaces the managed target after hash verification and extraction succeed.
- Existing Git snapshots remain readable and deploy through the current path.
- No operation silently scans entire disks or follows symlinks outside a selected root.

## Testing

- Unit tests cover deterministic manifests, exclusions, limits, backward-compatible Git snapshots, and archive contents.
- SSH collector tests cover bounded inventory parsing and managed upload command construction.
- API tests cover snapshot creation, inventory persistence, and prepare payloads.
- Static UI tests cover simple-view inventory and managed snapshot status.
- The complete test suite and JavaScript syntax check must remain green.
