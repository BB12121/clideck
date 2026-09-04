# CliDeck

CliDeck is a local-first web console for monitoring and controlling CLI coding
agents across your computer and SSH servers.

It is built for people who keep Codex, Claude, or other agent CLIs running in
multiple terminals, VS Code remote hosts, and remote `screen` sessions. CliDeck
gives those sessions one shared control surface: see what is active, open recent
conversation history, continue a session, and start new remote sessions without
jumping between terminal windows.

## What It Does

- Monitors local Codex and Claude CLI transcripts.
- Monitors multiple SSH servers at the same time.
- Imports SSH targets from VS Code / OpenSSH config, or lets you add servers manually.
- Keeps the local machine as a permanent default host.
- Interleaves local and remote sessions by activity time.
- Opens each session in a chat-style page with Markdown, tables, and code blocks.
- Sends prompts to local Codex sessions from the browser.
- Sends prompts to remote Codex sessions running inside `screen`.
- Lets you manually associate a session with the correct remote `screen`.
- Creates new remote Codex `screen` sessions from the browser.
- Starts new remote Codex sessions in full-access mode and sends an initial `你好`
  prompt so the transcript appears quickly.
- Supports optional desktop notifications when sessions complete.
- Stores runtime server configuration locally, not in a cloud service.
- Includes the BiliNote backend for an integrated video-notes workspace; a
  second BiliNote checkout or frontend is not required.

## Why

Agent CLIs are powerful, but the moment you run several of them across local and
remote machines, the workflow becomes scattered:

- one session is waiting on a permission prompt,
- another finished ten minutes ago,
- a remote `screen` has the answer but your browser view is stale,
- a useful conversation is hidden in a transcript file,
- and the next prompt requires switching terminals again.

CliDeck turns those loose CLI processes into a single operator console.

## Quick Start

On Windows, double-click:

```text
CliDeck.cmd
```

The launcher creates a local `.venv`, installs CliDeck, starts the server, and
opens the console in your browser. Keep the launcher window open while using the
app. Press `Ctrl+C` in that window to stop it.

You can also run the same launcher from PowerShell and override the port:

```powershell
.\CliDeck.cmd -Port 7879
```

For a desktop-window experience that does not require opening a browser
yourself, double-click:

```text
CliDeckDesktop.cmd
```

The desktop launcher installs the optional `desktop` dependencies, starts the
same local CliDeck server, and opens the console inside a native desktop window.
It still keeps all runtime state local to this checkout.

Manual startup works on any platform:

```bash
git clone https://github.com/YOUR_NAME/clideck.git
cd clideck
python -m pip install -e .
python -m uvicorn app:app --host 127.0.0.1 --port 7878
```

Open:

```text
http://127.0.0.1:7878/agent-console/
```

On Unix-like systems you can also use:

```bash
bash run.sh
```

## Integrated Video Notes

The video-notes page includes BiliNote's backend capabilities directly in the
CliDeck workspace: video download, subtitle/audio transcription, screenshots,
Markdown notes, model settings, and time-based learning conversations. The
backend runs as a local child process; its legacy frontend remains available as
an external compatibility fallback when `CLIDECK_BILINOTE_ROOT` is configured.

Open **Video Notes → Settings** to configure an OpenAI-compatible provider,
models, platform Cookies, and the data directory. API keys and Cookies are
stored only in the local BiliNote data directory; the browser receives only a
masked status preview after saving.

On a second computer, clone or copy this CliDeck repository and run the normal
launcher. The launcher installs `requirements-bilinote.txt` into the local
`.venv`; FFmpeg must also be installed and available on `PATH` for audio/video
processing.

By default mutable BiliNote data is kept outside the repository:

- Windows: `%LOCALAPPDATA%/CliDeck/bilinote`
- Linux/macOS: `$XDG_DATA_HOME/CliDeck/bilinote` or `~/.local/share/CliDeck/bilinote`

The directory contains the SQLite database, note JSON/Markdown, downloaded
media cache, screenshots, uploads, and Cookies. Set
`CLIDECK_BILINOTE_DATA_ROOT` to choose another location. The settings page
persists this choice for subsequent restarts and rejects paths inside the
CliDeck repository to avoid accidentally committing runtime data. Set
`CLIDECK_BILINOTE_ROOT` only when you intentionally want to use an external
BiliNote checkout for compatibility.

See [docs/video-notes-migration.md](docs/video-notes-migration.md) and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the migration boundary and
upstream license information.

## Adding SSH Servers

If your SSH command is:

```bash
ssh -p 2222 root@connect.example.com
```

fill the server form as:

- host: `connect.example.com`
- user: `root`
- port: `2222`

Enable remote actions if you want CliDeck to create remote `screen` sessions or
send input to an existing remote `screen`.

## Remote Codex Sessions

When CliDeck creates a new remote Codex session, it runs:

```bash
codex --dangerously-bypass-approvals-and-sandbox
```

Then it sends `你好` and Enter to trigger the first turn. This is intentional:
remote `screen` sessions do not expose the same structured app-server approval
API as local Codex, so starting with full access keeps the web workflow smooth.

Use this only on servers and working directories you trust.

## Local Runtime Files

CliDeck writes local runtime state next to the app:

- `agent-console.toml`: SSH host configuration and optional plaintext passwords
- `agent-console-state.json`: local UI state, notification settings, and screen assignments

Both files are ignored by Git.

BiliNote video-learning data is stored in the user data directory described
above, rather than next to the source checkout.

## Development

```bash
python -m pip install -e .
python -m unittest discover -s tests/agent_console -v
python -m py_compile app.py agent_console/*.py agent_console/collectors/*.py
```

## License

MIT
