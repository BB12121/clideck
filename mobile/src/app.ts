import { BrowserQRCodeReader } from "@zxing/browser";
import { CliDeckApi } from "./api";
import { normalizeProfile, parsePairingUri } from "./pairing";
import { chooseSendRoute, sortSessions } from "./sessionActions";
import { loadActiveProfileId, loadProfiles, saveActiveProfileId, saveProfiles } from "./storage";
import type {
  ApprovalDecision,
  HostSnapshot,
  HostSession,
  Profile,
  ProfileDraft,
  ScreenKeyAction,
  SnapshotResponse,
  TimelineResponse,
} from "./types";

type ApiLike = Pick<CliDeckApi, "ping" | "snapshot" | "timeline" | "sendText" | "sendScreenKey" | "approvals" | "resolveApproval">;

type ApprovalItem = {
  id: string;
  status?: string | null;
  title?: string | null;
  detail?: string | null;
  reason?: string | null;
  options?: string[] | null;
};

type QrReaderLike = {
  decodeOnceFromVideoDevice(deviceId?: string, previewElem?: string | HTMLVideoElement): Promise<{ getText(): string }>;
  reset?: () => void;
};

type AppDeps = {
  loadProfiles: typeof loadProfiles;
  saveProfiles: typeof saveProfiles;
  loadActiveProfileId: typeof loadActiveProfileId;
  saveActiveProfileId: typeof saveActiveProfileId;
  apiFactory: (profile: Profile) => ApiLike;
  qrReaderFactory: () => QrReaderLike;
};

type AppState = {
  profiles: Profile[];
  activeProfile: Profile | null;
  snapshot: SnapshotResponse | null;
  selectedKey: string | null;
  timeline: TimelineResponse | null;
  approvals: ApprovalItem[];
  setupDraft: ProfileDraft;
  error: string | null;
  busy: boolean;
  loadingSession: boolean;
};

const defaultDeps: AppDeps = {
  loadProfiles,
  saveProfiles,
  loadActiveProfileId,
  saveActiveProfileId,
  apiFactory: (profile) => new CliDeckApi(profile),
  qrReaderFactory: () => new BrowserQRCodeReader(),
};

export function createCliDeckMobileApp(root: HTMLElement, overrides: Partial<AppDeps> = {}) {
  const deps: AppDeps = { ...defaultDeps, ...overrides };
  const state: AppState = {
    profiles: [],
    activeProfile: null,
    snapshot: null,
    selectedKey: null,
    timeline: null,
    approvals: [],
    setupDraft: { host: "", port: 7878, token: "", name: "" },
    error: null,
    busy: false,
    loadingSession: false,
  };
  let api: ApiLike | null = null;
  let qrReader: QrReaderLike | null = null;

  async function start(): Promise<void> {
    state.profiles = await deps.loadProfiles();
    const activeId = await deps.loadActiveProfileId();
    state.activeProfile = state.profiles.find((profile) => profile.id === activeId) ?? state.profiles[0] ?? null;
    if (!state.activeProfile) {
      renderSetup();
      return;
    }

    api = deps.apiFactory(state.activeProfile);
    try {
      await api.ping();
      await refresh(true);
    } catch (error) {
      state.error = errorMessage(error);
      renderSetup();
    }
  }

  async function saveProfile(draft: ProfileDraft): Promise<void> {
    const existing = state.profiles.find((row) => row.id === `${draft.host.trim()}:${draft.port}`);
    const profile = mergeProfile(existing, normalizeProfile(draft));
    const others = state.profiles.filter((row) => row.id !== profile.id);
    state.profiles = [profile, ...others];
    state.activeProfile = profile;
    state.selectedKey = null;
    state.timeline = null;
    state.approvals = [];
    await deps.saveProfiles(state.profiles);
    await deps.saveActiveProfileId(profile.id);
    api = deps.apiFactory(profile);
    await api.ping();
    await refresh(true);
  }

  async function switchProfile(profileId: string): Promise<void> {
    const profile = state.profiles.find((row) => row.id === profileId);
    if (!profile) return;
    state.activeProfile = profile;
    state.selectedKey = null;
    state.timeline = null;
    state.approvals = [];
    await deps.saveActiveProfileId(profile.id);
    api = deps.apiFactory(profile);
    await api.ping();
    await refresh(true);
  }

  async function refresh(force = false): Promise<void> {
    if (!api) return;
    state.busy = true;
    renderShell();
    try {
      state.snapshot = await api.snapshot(force);
      state.error = null;
      if (state.selectedKey && !findSession(state.selectedKey)) {
        state.selectedKey = null;
        state.timeline = null;
        state.approvals = [];
      }
    } catch (error) {
      state.error = errorMessage(error);
    } finally {
      state.busy = false;
      renderShell();
    }
  }

  async function openSession(key: string): Promise<void> {
    if (!api) return;
    state.selectedKey = key;
    state.timeline = null;
    state.approvals = [];
    state.loadingSession = true;
    renderShell();
    try {
      const row = findSession(key);
      const session = row?.session;
      const [timelineResponse, approvalsResponse] = await Promise.all([
        api.timeline(key, 120),
        shouldLoadApprovals(session) ? (api.approvals(key) as Promise<{ approvals?: ApprovalItem[] }>) : Promise.resolve({ approvals: [] }),
      ]);
      state.timeline = timelineResponse;
      state.approvals = Array.isArray(approvalsResponse.approvals) ? approvalsResponse.approvals : [];
      state.error = null;
    } catch (error) {
      state.error = errorMessage(error);
    } finally {
      state.loadingSession = false;
      renderShell();
    }
  }

  async function sendPrompt(key: string): Promise<void> {
    if (!api || !state.snapshot) return;
    const row = findSession(key);
    if (!row) return;
    const route = enabledSendRoute(row.session, row.host);
    const textarea = root.querySelector<HTMLTextAreaElement>("[data-compose]");
    const text = textarea?.value.trim() ?? "";
    if (!route || !text) return;
    await api.sendText(key, route, text);
    if (textarea) textarea.value = "";
    await openSession(key);
  }

  async function sendScreenAction(action: ScreenKeyAction): Promise<void> {
    if (!api || !state.selectedKey) return;
    await api.sendScreenKey(state.selectedKey, action);
    await openSession(state.selectedKey);
  }

  async function resolveApproval(approvalId: string, decision: ApprovalDecision): Promise<void> {
    if (!api || !state.selectedKey) return;
    await api.resolveApproval(state.selectedKey, approvalId, decision);
    await openSession(state.selectedKey);
  }

  async function scanQr(): Promise<void> {
    const video = root.querySelector<HTMLVideoElement>("#qr-video");
    if (!video) return;
    qrReader?.reset?.();
    qrReader = deps.qrReaderFactory();
    try {
      const result = await qrReader.decodeOnceFromVideoDevice(undefined, video);
      const draft = parsePairingUri(result.getText());
      state.setupDraft = { ...draft };
      state.error = null;
    } catch (error) {
      state.error = `QR scan failed: ${errorMessage(error)}`;
    } finally {
      qrReader?.reset?.();
      renderSetup();
    }
  }

  function renderSetup(): void {
    root.innerHTML = `
      <main class="setup">
        <section class="brand">
          <h1>CliDeck</h1>
          <p>Connect to CliDeck on the machine running your sessions.</p>
        </section>
        ${state.error ? `<p class="error" role="alert">${escapeHtml(state.error)}</p>` : ""}
        <form id="connect-form" class="panel">
          <label>Computer IP or host<input name="host" inputmode="url" autocomplete="off" value="${escapeAttr(state.setupDraft.host)}" required></label>
          <label>Port<input name="port" inputmode="numeric" value="${escapeAttr(String(state.setupDraft.port || 7878))}" required></label>
          <label>Token<input name="token" autocomplete="off" value="${escapeAttr(state.setupDraft.token)}" required></label>
          <label>Profile name<input name="name" autocomplete="off" value="${escapeAttr(state.setupDraft.name || "")}" placeholder="Optional label"></label>
          <button type="submit">Connect to CliDeck</button>
        </form>
        <section class="panel">
          <div class="section-heading">
            <strong>Pairing QR</strong>
            <button id="scan-qr" type="button">Scan QR</button>
          </div>
          <video id="qr-video" playsinline muted></video>
          <p class="hint">Manual setup stays available if camera access is denied.</p>
        </section>
        ${renderProfiles()}
      </main>`;

    root.querySelector("#connect-form")?.addEventListener("submit", (event) => {
      event.preventDefault();
      const form = new FormData(event.currentTarget as HTMLFormElement);
      const draft = {
        host: String(form.get("host") ?? ""),
        port: Number.parseInt(String(form.get("port") ?? "7878"), 10),
        token: String(form.get("token") ?? ""),
        name: String(form.get("name") ?? ""),
      };
      state.setupDraft = draft;
      void saveProfile(draft).catch((error) => {
        state.error = errorMessage(error);
        renderSetup();
      });
    });
    root.querySelector("#scan-qr")?.addEventListener("click", () => void scanQr());
    root.querySelectorAll<HTMLElement>("[data-profile-id]").forEach((button) => {
      button.addEventListener("click", () => {
        const profileId = button.dataset.profileId;
        if (!profileId) return;
        void switchProfile(profileId).catch((error) => {
          state.error = errorMessage(error);
          renderSetup();
        });
      });
    });
  }

  function renderShell(): void {
    if (!state.activeProfile) {
      renderSetup();
      return;
    }

    const selected = state.selectedKey ? findSession(state.selectedKey) : null;
    root.innerHTML = `
      <main class="app-shell">
        <header class="topbar">
          <div class="topbar-meta">
            <strong>${escapeHtml(state.activeProfile.name)}</strong>
            <span>${escapeHtml(state.activeProfile.host)}:${state.activeProfile.port}</span>
          </div>
          <div class="topbar-actions">
            <button id="change-profile" type="button">Hosts</button>
            <button id="refresh" type="button">${state.busy ? "Refreshing" : "Refresh"}</button>
          </div>
        </header>
        ${renderCounts()}
        ${state.error ? `<p class="error" role="alert">${escapeHtml(state.error)}</p>` : ""}
        ${selected ? renderDetail(selected.session, selected.host) : renderSessionList()}
      </main>`;

    root.querySelector("#refresh")?.addEventListener("click", () => void refresh(true));
    root.querySelector("#change-profile")?.addEventListener("click", () => {
      state.selectedKey = null;
      state.timeline = null;
      state.approvals = [];
      renderSetup();
    });
    root.querySelectorAll<HTMLElement>("[data-session-key]").forEach((button) => {
      button.addEventListener("click", () => {
        const key = button.dataset.sessionKey;
        if (!key) return;
        void openSession(key);
      });
    });
    root.querySelector("[data-back]")?.addEventListener("click", () => {
      state.selectedKey = null;
      state.timeline = null;
      state.approvals = [];
      renderShell();
    });
    root.querySelector("[data-send]")?.addEventListener("click", () => {
      if (state.selectedKey) {
        void sendPrompt(state.selectedKey).catch((error) => {
          state.error = errorMessage(error);
          renderShell();
        });
      }
    });
    root.querySelectorAll<HTMLElement>("[data-screen-action]").forEach((button) => {
      button.addEventListener("click", () => {
        const action = button.dataset.screenAction as ScreenKeyAction | undefined;
        if (!action) return;
        void sendScreenAction(action).catch((error) => {
          state.error = errorMessage(error);
          renderShell();
        });
      });
    });
    root.querySelectorAll<HTMLElement>("[data-approval-id]").forEach((button) => {
      button.addEventListener("click", () => {
        const approvalId = button.dataset.approvalId;
        const decision = button.dataset.approvalDecision as ApprovalDecision | undefined;
        if (!approvalId || !decision) return;
        void resolveApproval(approvalId, decision).catch((error) => {
          state.error = errorMessage(error);
          renderShell();
        });
      });
    });
  }

  function renderCounts(): string {
    const counts = state.snapshot?.counts ?? {};
    const entries = Object.entries(counts);
    if (!entries.length) return "";

    return `<section class="counts">${entries
      .map(
        ([label, value]) =>
          `<div class="count-chip"><strong>${escapeHtml(String(value))}</strong><span>${escapeHtml(label)}</span></div>`,
      )
      .join("")}</section>`;
  }

  function renderSessionList(): string {
    const rows = state.snapshot ? sortSessions(state.snapshot.hosts) : [];
    if (!rows.length) {
      return `<section class="empty">No sessions found.</section>`;
    }

    return `<section class="session-list">${rows
      .map(({ host, session }) => {
        const title = session.project_name || session.cwd || session.session_id || session.key;
        const subtitle = `${host.host_label} / ${session.platform}`;
        const summary = session.last_prompt || session.last_response || session.last_event || "No recent activity";
        return `<button class="session-row" type="button" data-session-key="${escapeAttr(session.key)}">
          <div class="row-head">
            <span class="status ${escapeAttr(session.status)}">${escapeHtml(session.status)}</span>
            <span class="confidence">${escapeHtml(session.confidence)}</span>
          </div>
          <strong>${escapeHtml(title)}</strong>
          <small>${escapeHtml(subtitle)}</small>
          <span class="summary">${escapeHtml(summary)}</span>
        </button>`;
      })
      .join("")}</section>`;
  }

  function renderDetail(session: HostSession, host: HostSnapshot): string {
    const route = enabledSendRoute(session, host);
    const screenKeys = route === "screen-input"
      ? `<div class="keybar">
        <button type="button" data-screen-action="enter">Enter</button>
        <button type="button" data-screen-action="escape">Esc</button>
        <button type="button" data-screen-action="up">Up</button>
        <button type="button" data-screen-action="down">Down</button>
        <button type="button" data-screen-action="ctrl_c">Ctrl-C</button>
      </div>`
      : "";
    return `<section class="detail">
      <div class="detail-header">
        <button type="button" data-back>Back</button>
        <div class="detail-title">
          <h2>${escapeHtml(session.project_name || session.cwd || session.key)}</h2>
          <p>${escapeHtml(session.host_id)} / ${escapeHtml(session.platform)} / ${escapeHtml(session.status)}</p>
        </div>
      </div>
      ${renderApprovals()}
      ${renderTimeline()}
      ${screenKeys}
      <footer class="composer">
        <textarea data-compose ${route ? "" : "disabled"} placeholder="${route ? "Send prompt" : "This session cannot accept input"}"></textarea>
        <button type="button" data-send ${route ? "" : "disabled"}>Send</button>
      </footer>
    </section>`;
  }

  function renderApprovals(): string {
    if (!state.approvals.length) return "";

    return `<section class="approval-list">${state.approvals
      .map((approval) => {
        const title = approval.title || approval.reason || approval.id;
        const actions = approvalActions(approval);
        return `<article class="approval-row">
          <div>
            <strong>${escapeHtml(title)}</strong>
            ${approval.detail ? `<p>${escapeHtml(approval.detail)}</p>` : ""}
            ${approval.reason ? `<p>${escapeHtml(approval.reason)}</p>` : ""}
          </div>
          <div class="approval-actions">
            ${actions
              .map(
                (action) =>
                  `<button type="button" data-approval-id="${escapeAttr(approval.id)}" data-approval-decision="${escapeAttr(action.decision)}">${escapeHtml(action.label)}</button>`,
              )
              .join("")}
          </div>
        </article>`;
      })
      .join("")}</section>`;
  }

  function renderTimeline(): string {
    if (state.loadingSession) {
      return `<section class="transcript">Loading transcript...</section>`;
    }
    if (!state.timeline) {
      return `<section class="transcript">No transcript loaded.</section>`;
    }

    const capture = state.timeline.terminal_capture ? `<pre>${escapeHtml(state.timeline.terminal_capture)}</pre>` : "";
    const rows = state.timeline.timeline
      .map((row) => `<article>${escapeHtml(typeof row === "string" ? row : JSON.stringify(row))}</article>`)
      .join("");
    const terminalError = state.timeline.terminal_error ? `<p class="hint">${escapeHtml(state.timeline.terminal_error)}</p>` : "";
    return `<section class="transcript">${capture}${rows || "<p>No transcript rows.</p>"}${terminalError}</section>`;
  }

  function renderProfiles(): string {
    if (!state.profiles.length) return "";

    return `<section class="profiles">${state.profiles
      .map(
        (profile) => `<button class="profile-row" type="button" data-profile-id="${escapeAttr(profile.id)}">
          <strong>${escapeHtml(profile.name)}</strong>
          <span>${escapeHtml(profile.host)}:${profile.port}</span>
        </button>`,
      )
      .join("")}</section>`;
  }

  function findSession(key: string): { host: HostSnapshot; session: HostSession } | null {
    for (const host of state.snapshot?.hosts ?? []) {
      const session = host.sessions.find((row) => row.key === key);
      if (session) {
        return { host, session };
      }
    }
    return null;
  }

  return { start };
}

function mergeProfile(existing: Profile | undefined, next: Profile): Profile {
  if (!existing) return next;
  return {
    ...next,
    createdAt: existing.createdAt,
  };
}

function shouldLoadApprovals(session: HostSession | undefined): boolean {
  return Boolean(session && session.host_id === "local" && session.platform === "codex" && session.session_id);
}

function enabledSendRoute(session: HostSession, host: HostSnapshot): ReturnType<typeof chooseSendRoute> {
  const route = chooseSendRoute(session);
  if (route === "screen-input" && host.enable_actions !== true) {
    return null;
  }
  return route;
}

const APPROVAL_ACTIONS: Array<{ decision: ApprovalDecision; label: string; aliases: string[] }> = [
  { decision: "accept", label: "Approve", aliases: ["approve", "allow"] },
  { decision: "acceptForSession", label: "Session", aliases: ["approve_for_session", "approveForSession", "allowForSession"] },
  { decision: "decline", label: "Deny", aliases: ["deny", "reject"] },
  { decision: "cancel", label: "Abort", aliases: ["abort"] },
];

function approvalActions(approval: ApprovalItem): Array<{ decision: ApprovalDecision; label: string }> {
  if (!Array.isArray(approval.options) || approval.options.length === 0) {
    return APPROVAL_ACTIONS;
  }
  const allowed = new Set(approval.options.map((option) => option.trim()).filter(Boolean));
  return APPROVAL_ACTIONS.filter((action) => allowed.has(action.decision) || action.aliases.some((alias) => allowed.has(alias)));
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (char) => HTML_ESCAPE[char] ?? char);
}

function escapeAttr(value: string): string {
  return escapeHtml(value);
}

const HTML_ESCAPE: Record<string, string> = {
  "&": "&amp;",
  "<": "&lt;",
  ">": "&gt;",
  '"': "&quot;",
  "'": "&#39;",
};
