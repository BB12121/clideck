import { BrowserQRCodeReader } from "@zxing/browser";
import { Capacitor } from "@capacitor/core";
import { LocalNotifications } from "@capacitor/local-notifications";
import { CliDeckApi } from "./api";
import { normalizeProfile, parsePairingUri } from "./pairing";
import { chooseSendRoute, sortSessions } from "./sessionActions";
import { loadActiveProfileId, loadProfiles, saveActiveProfileId, saveBackgroundKnownStatuses, saveProfiles } from "./storage";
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

type JsonRecord = Record<string, unknown>;

type TranscriptMessage = {
  kind: "user" | "assistant" | "tool" | "system";
  label: string;
  text: string;
};

type TranscriptScrollSnapshot = {
  previousHeight: number;
  previousTop: number;
};

type ComposerSnapshot = {
  key: string;
  selectionStart: number | null;
  selectionEnd: number | null;
};

type SessionStatusItem = {
  status: string;
  host: HostSnapshot;
  session: HostSession;
};

type AppDeps = {
  loadProfiles: typeof loadProfiles;
  saveProfiles: typeof saveProfiles;
  loadActiveProfileId: typeof loadActiveProfileId;
  saveActiveProfileId: typeof saveActiveProfileId;
  apiFactory: (profile: Profile) => ApiLike;
  qrReaderFactory: () => QrReaderLike;
  autoRefreshMs: number | null;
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
  loadingOlder: boolean;
  olderError: string | null;
  loadedAt: number | null;
  knownSessionStatuses: Map<string, SessionStatusItem>;
  notifiedCompletedKeys: Set<string>;
  completionNotice: { title: string; body: string } | null;
};

const AUTO_REFRESH_MS = 15_000;
const COMPLETED_STATUS = "completed";
const SYSTEM_NOTIFICATION_CHANNEL = "clideck-task-completions-v2";
const TIMELINE_LIMIT = 120;
const SESSION_SUMMARY_LIMIT = 116;

const defaultDeps: AppDeps = {
  loadProfiles,
  saveProfiles,
  loadActiveProfileId,
  saveActiveProfileId,
  apiFactory: (profile) => new CliDeckApi(profile),
  qrReaderFactory: () => new BrowserQRCodeReader(),
  autoRefreshMs: AUTO_REFRESH_MS,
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
    loadingOlder: false,
    olderError: null,
    loadedAt: null,
    knownSessionStatuses: new Map(),
    notifiedCompletedKeys: new Set(),
    completionNotice: null,
  };
  let api: ApiLike | null = null;
  let qrReader: QrReaderLike | null = null;
  let pendingTranscriptScroll: "latest" | TranscriptScrollSnapshot | null = null;
  let autoRefreshTimer: ReturnType<typeof setInterval> | null = null;
  let autoRefreshInFlight = false;
  let completionNoticeTimer: ReturnType<typeof setTimeout> | null = null;
  let visibilityListenerStarted = false;
  let systemNotificationsReady = false;
  const composeDrafts = new Map<string, string>();

  async function start(): Promise<void> {
    renderStartup();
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
      void prepareSystemNotifications();
      await refresh(true);
      startAutoRefresh();
    } catch (error) {
      state.error = errorMessage(error);
      renderSetup();
    }
  }

  function renderStartup(): void {
    root.innerHTML = `
      <main class="startup">
        <section class="brand">
          <h1>CliDeck</h1>
          <p>Connecting to CliDeck...</p>
        </section>
        <div class="startup-spinner" aria-hidden="true"></div>
      </main>`;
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
    state.loadingOlder = false;
    state.olderError = null;
    resetRefreshTracking();
    await deps.saveProfiles(state.profiles);
    await deps.saveActiveProfileId(profile.id);
    api = deps.apiFactory(profile);
    await api.ping();
    void prepareSystemNotifications();
    await refresh(true);
    startAutoRefresh();
  }

  async function switchProfile(profileId: string): Promise<void> {
    const profile = state.profiles.find((row) => row.id === profileId);
    if (!profile) return;
    state.activeProfile = profile;
    state.selectedKey = null;
    state.timeline = null;
    state.approvals = [];
    state.loadingOlder = false;
    state.olderError = null;
    resetRefreshTracking();
    await deps.saveActiveProfileId(profile.id);
    api = deps.apiFactory(profile);
    await api.ping();
    void prepareSystemNotifications();
    await refresh(true);
    startAutoRefresh();
  }

  async function refresh(force = false, quiet = false): Promise<void> {
    if (!api) return;
    if (!quiet) {
      state.busy = true;
      renderShell();
    }
    try {
      const nextSnapshot = await api.snapshot(force);
      detectCompletedSessions(nextSnapshot.hosts);
      state.snapshot = nextSnapshot;
      state.loadedAt = Date.now();
      await saveBackgroundKnownStatuses(nextSnapshot);
      state.error = null;
      if (state.selectedKey && !findSession(state.selectedKey)) {
        state.selectedKey = null;
        state.timeline = null;
        state.approvals = [];
        state.loadingOlder = false;
        state.olderError = null;
      }
    } catch (error) {
      if (!quiet) {
        state.error = errorMessage(error);
      }
    } finally {
      if (!quiet) {
        state.busy = false;
        renderShell();
      }
    }
  }

  async function refreshOpenSession(key: string, scrollMode: "latest" | "preserve" = "latest"): Promise<void> {
    if (!api) return;
    const row = findSession(key);
    if (!row) return;
    const keepLatest = scrollMode === "latest" || isTranscriptNearBottom();
    const scrollSnapshot = keepLatest ? null : transcriptScrollSnapshot();
    const [timelineResponse, approvalsResponse] = await Promise.all([
      api.timeline(key, TIMELINE_LIMIT),
      shouldLoadApprovals(row.session) ? (api.approvals(key) as Promise<{ approvals?: ApprovalItem[] }>) : Promise.resolve({ approvals: [] }),
    ]);
    if (state.selectedKey !== key) return;
    state.timeline = timelineResponse;
    state.approvals = Array.isArray(approvalsResponse.approvals) ? approvalsResponse.approvals : [];
    state.error = null;
    pendingTranscriptScroll = keepLatest ? "latest" : scrollSnapshot;
  }

  async function autoRefresh(): Promise<void> {
    if (autoRefreshInFlight || !api || !state.activeProfile) return;
    autoRefreshInFlight = true;
    const selectedKey = state.selectedKey;
    try {
      await refresh(true, true);
      if (selectedKey && state.selectedKey === selectedKey) {
        await refreshOpenSession(selectedKey, "preserve");
        renderShell();
      } else {
        renderShell();
      }
    } finally {
      autoRefreshInFlight = false;
    }
  }

  function startAutoRefresh(): void {
    if (!deps.autoRefreshMs || deps.autoRefreshMs <= 0) return;
    if (autoRefreshTimer) {
      clearInterval(autoRefreshTimer);
    }
    autoRefreshTimer = setInterval(() => void autoRefresh(), deps.autoRefreshMs);
    (autoRefreshTimer as { unref?: () => void }).unref?.();
    if (!visibilityListenerStarted && typeof document !== "undefined") {
      visibilityListenerStarted = true;
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) {
          void autoRefresh();
        }
      });
    }
  }

  async function openSession(key: string): Promise<void> {
    if (!api) return;
    state.selectedKey = key;
    state.timeline = null;
    state.approvals = [];
    state.loadingOlder = false;
    state.olderError = null;
    state.loadingSession = true;
    renderShell();
    try {
      const row = findSession(key);
      const session = row?.session;
      const [timelineResponse, approvalsResponse] = await Promise.all([
        api.timeline(key, TIMELINE_LIMIT),
        shouldLoadApprovals(session) ? (api.approvals(key) as Promise<{ approvals?: ApprovalItem[] }>) : Promise.resolve({ approvals: [] }),
      ]);
      state.timeline = timelineResponse;
      state.approvals = Array.isArray(approvalsResponse.approvals) ? approvalsResponse.approvals : [];
      state.error = null;
      pendingTranscriptScroll = "latest";
    } catch (error) {
      state.error = errorMessage(error);
    } finally {
      state.loadingSession = false;
      renderShell();
    }
  }

  async function loadOlderTimeline(): Promise<void> {
    if (!api || !state.selectedKey || !state.timeline || state.loadingSession || state.loadingOlder) return;
    if (!state.timeline.has_more || state.timeline.next_before === null) return;
    const key = state.selectedKey;
    const before = state.timeline.next_before;
    const previousScroll = transcriptScrollSnapshot();
    state.loadingOlder = true;
    state.olderError = null;
    renderShell();
    try {
      const olderTimeline = await api.timeline(key, TIMELINE_LIMIT, before);
      if (state.selectedKey !== key || !state.timeline) return;
      state.timeline = {
        ...state.timeline,
        timeline: [...olderTimeline.timeline, ...state.timeline.timeline],
        next_before: olderTimeline.next_before,
        has_more: olderTimeline.has_more,
        error: olderTimeline.error ?? state.timeline.error,
      };
      state.error = null;
      pendingTranscriptScroll = previousScroll;
    } catch (error) {
      if (state.selectedKey === key) {
        state.olderError = errorMessage(error);
      }
    } finally {
      state.loadingOlder = false;
      if (state.selectedKey === key) {
        renderShell();
      }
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
    composeDrafts.set(key, "");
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

    const composerSnapshot = captureComposerSnapshot();
    const selected = state.selectedKey ? findSession(state.selectedKey) : null;
    const scrollAfterRender = selected && state.timeline && !state.loadingSession ? pendingTranscriptScroll : null;
    pendingTranscriptScroll = null;
    root.innerHTML = `
      <main class="app-shell ${selected ? "chat-page" : "home-page"}">
        ${selected ? "" : renderTopbar()}
        ${selected ? "" : renderCounts()}
        ${renderCompletionNotice()}
        ${state.error ? `<p class="error" role="alert">${escapeHtml(state.error)}</p>` : ""}
        ${selected ? renderDetail(selected.session, selected.host) : renderSessionList()}
      </main>`;

    root.querySelector("#refresh")?.addEventListener("click", () => void refresh(true));
    root.querySelector("#change-profile")?.addEventListener("click", () => {
      state.selectedKey = null;
      state.timeline = null;
      state.approvals = [];
      state.loadingOlder = false;
      state.olderError = null;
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
      state.loadingOlder = false;
      state.olderError = null;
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
    root.querySelector<HTMLTextAreaElement>("[data-compose]")?.addEventListener("input", (event) => {
      if (!state.selectedKey) return;
      composeDrafts.set(state.selectedKey, (event.currentTarget as HTMLTextAreaElement).value);
    });
    root.querySelectorAll<HTMLButtonElement>("[data-copy-message]").forEach((button) => {
      button.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        void copyMessageText(button);
      });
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
    root.querySelector("[data-load-older]")?.addEventListener("click", () => void loadOlderTimeline());
    root.querySelector("[data-dismiss-completion]")?.addEventListener("click", () => {
      clearCompletionNotice();
      renderShell();
    });
    const transcript = root.querySelector<HTMLElement>("[data-transcript]");
    transcript?.addEventListener("scroll", () => {
      if (transcript.scrollTop <= 48) {
        void loadOlderTimeline();
      }
    });
    if (selected && state.timeline && !state.loadingSession) {
      if (scrollAfterRender === "latest") {
        scrollTranscriptToLatest();
      } else if (scrollAfterRender) {
        restoreTranscriptScroll(scrollAfterRender);
      }
    }
    restoreComposerSnapshot(composerSnapshot);
  }

  async function copyMessageText(button: HTMLButtonElement): Promise<void> {
    const text = button.dataset.copyText ?? "";
    if (!text) return;
    try {
      await writeClipboardText(text);
      button.textContent = "Copied";
      window.setTimeout(() => {
        button.textContent = "Copy";
      }, 1400);
    } catch (error) {
      state.error = `Could not copy message: ${errorMessage(error)}`;
      renderShell();
    }
  }

  function renderTopbar(): string {
    if (!state.activeProfile) return "";
    return `<header class="topbar">
      <div class="topbar-meta">
        <strong>${escapeHtml(state.activeProfile.name)}</strong>
        <span>${escapeHtml(state.activeProfile.host)}:${state.activeProfile.port}</span>
      </div>
      <div class="topbar-actions">
        <button id="change-profile" type="button">Hosts</button>
        <button id="refresh" type="button">${state.busy ? "Refreshing" : "Refresh"}</button>
      </div>
    </header>`;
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

  function renderCompletionNotice(): string {
    if (!state.completionNotice) return "";
    return `<section class="completion-notice" role="status" aria-live="polite">
      <div>
        <strong>${escapeHtml(state.completionNotice.title)}</strong>
        <span>${escapeHtml(state.completionNotice.body)}</span>
      </div>
      <button type="button" aria-label="Dismiss completion notice" data-dismiss-completion>Dismiss</button>
    </section>`;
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
        const summary = sessionSummary(session);
        const compactSummary = truncateText(summary, SESSION_SUMMARY_LIMIT);
        return `<button class="session-row" type="button" data-session-key="${escapeAttr(session.key)}">
          <div class="row-head">
            <span class="status ${escapeAttr(session.status)}">${escapeHtml(session.status)}</span>
            <span class="confidence">${escapeHtml(session.confidence)}</span>
          </div>
          <strong>${escapeHtml(title)}</strong>
          <small>${escapeHtml(subtitle)}</small>
          <span class="summary" title="${escapeAttr(summary)}">${escapeHtml(compactSummary)}</span>
        </button>`;
      })
      .join("")}</section>`;
  }

  function renderDetail(session: HostSession, host: HostSnapshot): string {
    const route = enabledSendRoute(session, host);
    const draft = state.selectedKey ? composeDrafts.get(state.selectedKey) ?? "" : "";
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
      <footer class="composer">
        <textarea data-compose ${route ? "" : "disabled"} placeholder="${route ? "Send prompt" : "This session cannot accept input"}">${escapeHtml(draft)}</textarea>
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
      return `<section class="transcript" data-transcript>Loading transcript...</section>`;
    }
    if (!state.timeline) {
      return `<section class="transcript" data-transcript>No transcript loaded.</section>`;
    }

    const messages = dedupeMessages(state.timeline.timeline.flatMap(transcriptMessages).filter((message) => message.text.trim())).filter(isDialogueMessage);
    const capture = !messages.length && state.timeline.terminal_capture ? `<pre class="terminal-capture">${escapeHtml(state.timeline.terminal_capture)}</pre>` : "";
    const rows = messages.map(renderChatMessage).join("");
    const terminalError = state.timeline.terminal_error ? `<p class="hint">${escapeHtml(state.timeline.terminal_error)}</p>` : "";
    return `<section class="transcript" data-transcript>${renderOlderControl()}${capture}${rows || "<p>No transcript rows.</p>"}${terminalError}</section>`;
  }

  function renderOlderControl(): string {
    if (state.loadingOlder) {
      return `<div class="load-older-status">Loading earlier messages...</div>`;
    }
    if (state.olderError) {
      return `<button class="load-older" type="button" data-load-older>Retry earlier messages</button>`;
    }
    if (state.timeline?.has_more && state.timeline.next_before !== null) {
      return `<button class="load-older" type="button" data-load-older>Load earlier messages</button>`;
    }
    return "";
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

  function detectCompletedSessions(hosts: HostSnapshot[]): void {
    const nextStatuses = new Map<string, SessionStatusItem>();
    const completed: SessionStatusItem[] = [];
    for (const host of hosts) {
      for (const session of host.sessions) {
        const status = session.status || "";
        const previous = state.knownSessionStatuses.get(session.key);
        nextStatuses.set(session.key, { status, host, session });
        if (!state.loadedAt || status !== COMPLETED_STATUS || state.notifiedCompletedKeys.has(session.key)) continue;
        if (previous && previous.status !== COMPLETED_STATUS) {
          completed.push({ status, host, session });
          state.notifiedCompletedKeys.add(session.key);
        }
      }
    }
    state.knownSessionStatuses = nextStatuses;
    if (completed.length) {
      showCompletionNotice(completed);
    }
  }

  function showCompletionNotice(completed: SessionStatusItem[]): void {
    const [first] = completed;
    const title = completed.length === 1 ? "Task completed" : `${completed.length} tasks completed`;
    const body =
      completed.length === 1
        ? sessionTitle(first.session, first.host)
        : completed.map(({ session, host }) => sessionTitle(session, host)).slice(0, 3).join(", ");
    state.completionNotice = { title, body };
    void notifySystemCompletion(title, body, completed);
    if (completionNoticeTimer) {
      clearTimeout(completionNoticeTimer);
    }
    completionNoticeTimer = setTimeout(() => {
      clearCompletionNotice();
      renderShell();
    }, 10_000);
  }

  function clearCompletionNotice(): void {
    state.completionNotice = null;
    if (completionNoticeTimer) {
      clearTimeout(completionNoticeTimer);
      completionNoticeTimer = null;
    }
  }

  function resetRefreshTracking(): void {
    state.loadedAt = null;
    state.knownSessionStatuses = new Map();
    state.notifiedCompletedKeys = new Set();
    clearCompletionNotice();
  }

  function sessionTitle(session: HostSession, host: HostSnapshot): string {
    return session.project_name || session.cwd || session.session_id || `${host.host_label} ${session.platform}`;
  }

  async function prepareSystemNotifications(): Promise<boolean> {
    if (!Capacitor.isNativePlatform()) return false;
    try {
      let permission = await LocalNotifications.checkPermissions();
      if (permission.display !== "granted") {
        permission = await LocalNotifications.requestPermissions();
      }
      if (permission.display !== "granted") return false;
      await LocalNotifications.createChannel({
        id: SYSTEM_NOTIFICATION_CHANNEL,
        name: "CliDeck task completions",
        description: "Alerts when a CliDeck task completes.",
        importance: 5,
        visibility: 1,
        lights: true,
        lightColor: "#22c55e",
        vibration: true,
      });
      systemNotificationsReady = true;
      return true;
    } catch {
      return false;
    }
  }

  async function notifySystemCompletion(title: string, body: string, completed: SessionStatusItem[]): Promise<void> {
    if (!Capacitor.isNativePlatform()) return;
    if (!systemNotificationsReady && !(await prepareSystemNotifications())) return;
    const key = completed.map(({ session }) => session.key).join("|") || body;
    await LocalNotifications.schedule({
      notifications: [
        {
          id: positiveNotificationId(key),
          title: `CliDeck ${title.toLowerCase()}`,
          body,
          largeBody: body,
          channelId: SYSTEM_NOTIFICATION_CHANNEL,
          autoCancel: true,
          smallIcon: "ic_stat_clideck",
        },
      ],
    });
  }

  function scrollTranscriptToLatest(): void {
    scheduleAfterLayout(() => {
      const transcript = root.querySelector<HTMLElement>("[data-transcript]");
      if (!transcript) return;
      const top = transcript.scrollHeight;
      transcript.scrollTop = top;
      if (typeof transcript.scrollTo === "function") {
        transcript.scrollTo({ top, behavior: "auto" });
      }
    });
  }

  function restoreTranscriptScroll(snapshot: TranscriptScrollSnapshot): void {
    scheduleAfterLayout(() => {
      const transcript = root.querySelector<HTMLElement>("[data-transcript]");
      if (!transcript) return;
      const heightDelta = transcript.scrollHeight - snapshot.previousHeight;
      transcript.scrollTop = snapshot.previousTop + Math.max(0, heightDelta);
    });
  }

  function isTranscriptNearBottom(): boolean {
    const transcript = root.querySelector<HTMLElement>("[data-transcript]");
    if (!transcript) return true;
    return transcript.scrollHeight - transcript.scrollTop - transcript.clientHeight <= 96;
  }

  function transcriptScrollSnapshot(): TranscriptScrollSnapshot {
    const transcript = root.querySelector<HTMLElement>("[data-transcript]");
    return {
      previousHeight: transcript?.scrollHeight ?? 0,
      previousTop: transcript?.scrollTop ?? 0,
    };
  }

  function captureComposerSnapshot(): ComposerSnapshot | null {
    if (!state.selectedKey) return null;
    const composer = root.querySelector<HTMLTextAreaElement>("[data-compose]");
    if (!composer) return null;
    composeDrafts.set(state.selectedKey, composer.value);
    if (document.activeElement !== composer) return null;
    return {
      key: state.selectedKey,
      selectionStart: composer.selectionStart,
      selectionEnd: composer.selectionEnd,
    };
  }

  function restoreComposerSnapshot(snapshot: ComposerSnapshot | null): void {
    if (!snapshot || state.selectedKey !== snapshot.key) return;
    const composer = root.querySelector<HTMLTextAreaElement>("[data-compose]");
    if (!composer || composer.disabled) return;
    composer.focus();
    if (snapshot.selectionStart !== null && snapshot.selectionEnd !== null) {
      composer.setSelectionRange(snapshot.selectionStart, snapshot.selectionEnd);
    }
  }

  function scheduleAfterLayout(callback: () => void): void {
    setTimeout(() => {
      callback();
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(callback);
      }
    }, 0);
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

function sessionSummary(session: HostSession): string {
  return normalizeWhitespace(session.last_prompt || session.last_response || session.last_event || "No recent activity");
}

function normalizeWhitespace(text: string): string {
  return text.replace(/\s+/g, " ").trim();
}

function positiveNotificationId(value: string): number {
  let hash = 0;
  for (let index = 0; index < value.length; index++) {
    hash = (Math.imul(31, hash) + value.charCodeAt(index)) | 0;
  }
  return (hash & 0x7fffffff) || 1;
}

async function writeClipboardText(text: string): Promise<void> {
  if (navigator.clipboard && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.left = "-9999px";
  document.body.appendChild(area);
  area.focus();
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  if (!copied) {
    throw new Error("clipboard copy failed");
  }
}

function transcriptMessages(row: unknown): TranscriptMessage[] {
  if (isInternalTranscriptRow(row)) return [];
  const payload = rowPayload(row);
  const content = messageContent(payload);
  if (!Array.isArray(content)) {
    return splitThinkTagMessages(messageKind(row), messageLabel(row), messageText(row));
  }

  const message = messageObject(payload);
  const role = textValue(payload.role) || textValue(message?.role);
  const rowKind = messageKind(row);
  const dialogueKind: TranscriptMessage["kind"] = role === "user" || rowKind === "user" ? "user" : "assistant";
  const dialogueLabel = dialogueKind === "user" ? "You" : transcriptPlatform(row);
  const messages: TranscriptMessage[] = [];

  for (const block of content) {
    if (typeof block === "string") {
      messages.push(...splitThinkTagMessages(dialogueKind, dialogueLabel, block));
      continue;
    }
    if (!isRecord(block)) continue;
    const blockType = textValue(block.type);
    if (blockType === "thinking") {
      const text = contentText(block.thinking ?? block.content ?? block.text).trim();
      if (text) messages.push({ kind: "system", label: "Thinking", text });
      continue;
    }
    if (blockType === "tool_use" || blockType === "tool_result") {
      const text = renderToolBlock(block).trim();
      if (text) messages.push({ kind: "tool", label: "Tool", text });
      continue;
    }
    const text = contentText(block.text ?? block.content ?? block.output ?? block.input).trim();
    if (text) messages.push(...splitThinkTagMessages(dialogueKind, dialogueLabel, text));
  }

  return messages;
}

function dedupeMessages(messages: TranscriptMessage[]): TranscriptMessage[] {
  const seenDialogueText = new Set<string>();
  return messages.filter((message) => {
    if (message.kind !== "assistant" && message.kind !== "user") return true;
    const key = normalizeWhitespace(message.text);
    if (!key) return false;
    const scopedKey = `${message.kind}:${key}`;
    if (seenDialogueText.has(scopedKey)) return false;
    seenDialogueText.add(scopedKey);
    return true;
  });
}

function isDialogueMessage(message: TranscriptMessage): boolean {
  return message.kind === "user" || message.kind === "assistant";
}

function rowPayload(row: unknown): JsonRecord {
  if (!isRecord(row)) return {};
  const payload = row.payload;
  if (!isRecord(payload)) return row;
  return isRecord(payload.item) ? payload.item : payload;
}

function messageObject(payload: JsonRecord): JsonRecord | null {
  return isRecord(payload.message) ? payload.message : null;
}

function messageContent(payload: JsonRecord): unknown {
  const message = messageObject(payload);
  return message ? message.content : payload.content;
}

function messageBlockTypes(payload: JsonRecord): string[] {
  const content = messageContent(payload);
  if (!Array.isArray(content)) return [];
  return content.map((item) => (isRecord(item) ? textValue(item.type) : "")).filter(Boolean);
}

function messageText(row: unknown): string {
  const payload = rowPayload(row);
  const type = textValue(payload.type);
  if (type === "token_count") return "";
  if (type === "reasoning") return contentText(payload.summary).trim();
  if (typeof payload.message === "string") return payload.message.trim();
  if (typeof payload.last_agent_message === "string") return payload.last_agent_message.trim();
  if (typeof payload.codex_error_info === "string") return payload.codex_error_info.trim();
  const directContent = contentText(messageContent(payload)).trim();
  if (directContent) return directContent;
  if (typeof payload.arguments === "string") return payload.arguments.trim();
  if (typeof payload.output === "string") return payload.output.trim();
  if (isRecord(payload.action)) {
    return contentText(payload.action.command ?? payload.action.input ?? payload.action).trim();
  }
  return (typeof row === "string" ? row : JSON.stringify(row, null, 2) ?? "").trim();
}

function messageKind(row: unknown): TranscriptMessage["kind"] {
  const payload = rowPayload(row);
  const rowType = isRecord(row) ? textValue(row.type) : "";
  const type = textValue(payload.type) || rowType;
  const message = messageObject(payload);
  const role = textValue(payload.role) || textValue(message?.role);
  const blockTypes = messageBlockTypes(payload);
  if (blockTypes.some((item) => item === "tool_use" || item === "tool_result")) return "tool";
  if (type === "user_message" || role === "user") return "user";
  if (type === "agent_message" || type === "task_complete" || role === "assistant") return "assistant";
  if (type.includes("function") || type.includes("tool") || type.includes("shell") || type.includes("exec")) return "tool";
  return "system";
}

function messageLabel(row: unknown): string {
  const kind = messageKind(row);
  if (kind === "user") return "You";
  if (kind === "assistant") return transcriptPlatform(row);
  if (kind === "tool") return "Tool";
  const payload = rowPayload(row);
  const rowType = isRecord(row) ? textValue(row.type) : "";
  return textValue(payload.type) || rowType || "System";
}

function transcriptPlatform(row: unknown): string {
  const payload = rowPayload(row);
  const rowType = isRecord(row) ? textValue(row.type) : "";
  return rowType === "assistant" || rowType === "user" || payload.sessionId || payload.uuid || payload.parentUuid ? "Claude" : "Codex";
}

function splitThinkTagMessages(kind: TranscriptMessage["kind"], label: string, text: string): TranscriptMessage[] {
  const value = String(text || "");
  const messages: TranscriptMessage[] = [];
  let cursor = 0;
  const pattern = /<think>([\s\S]*?)<\/think>/gi;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(value)) !== null) {
    const before = value.slice(cursor, match.index).trim();
    if (before) messages.push({ kind, label, text: before });
    const thinking = String(match[1] || "").trim();
    if (thinking) messages.push({ kind: "system", label: "Thinking", text: thinking });
    cursor = match.index + match[0].length;
  }
  const after = value.slice(cursor).trim();
  if (after) messages.push({ kind, label, text: after });
  return messages.length ? messages : value.trim() ? [{ kind, label, text: value.trim() }] : [];
}

function isInternalTranscriptRow(row: unknown): boolean {
  const payload = rowPayload(row);
  const rowType = isRecord(row) ? textValue(row.type) : "";
  const type = textValue(payload.type) || rowType;
  const message = messageObject(payload);
  const role = textValue(payload.role) || textValue(message?.role);
  if (["last-prompt", "permission-mode", "file-history-snapshot", "attachment", "ai-title", "turn_context"].includes(type)) return true;
  if (role === "developer" || role === "system") return true;
  const text = messageText(row);
  return [
    "<environment_context>",
    "<permissions instructions>",
    "<app-context>",
    "<personality_spec>",
    "<collaboration_mode>",
    "<skills_instructions>",
    "<plugins_instructions>",
    "<environment_context",
    "<filesystem>",
    "<workspace_roots>",
  ].some((marker) => text.includes(marker));
}

function renderChatMessage(message: TranscriptMessage): string {
  const isDialogue = message.kind === "user" || message.kind === "assistant";
  const copyButton = `<button class="copy-message" type="button" data-copy-message data-copy-text="${escapeAttr(message.text)}">Copy</button>`;
  if (!isDialogue) {
    const summary = truncateText(message.text.replace(/\s+/g, " "), 96);
    return `<details class="chat-message ${escapeAttr(message.kind)}">
      <summary>
        <span class="chat-role">${escapeHtml(message.label)}</span>
        <span class="chat-summary">${escapeHtml(summary || "event")}</span>
        ${copyButton}
      </summary>
      <div class="chat-bubble raw">${escapeHtml(message.text)}</div>
    </details>`;
  }

  return `<article class="chat-message ${escapeAttr(message.kind)}">
    <div class="chat-meta">
      <div class="chat-role">${escapeHtml(message.label)}</div>
      ${copyButton}
    </div>
    <div class="chat-bubble markdown">${renderMarkdown(message.text)}</div>
  </article>`;
}

function truncateText(text: string, limit: number): string {
  const value = text.trim();
  if (value.length <= limit) return value;
  return `${value.slice(0, limit)}...`;
}

function renderMarkdown(text: string): string {
  const lines = String(text || "").replaceAll("\r\n", "\n").split("\n");
  const html: string[] = [];
  let plain: string[] = [];
  let code: string[] = [];
  let inCode = false;

  const flushPlain = () => {
    if (!plain.length) return;
    html.push(renderMarkdownBlocks(plain));
    plain = [];
  };
  const flushCode = () => {
    html.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
    code = [];
  };

  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      if (inCode) {
        flushCode();
        inCode = false;
      } else {
        flushPlain();
        inCode = true;
      }
      continue;
    }
    if (inCode) {
      code.push(line);
    } else {
      plain.push(line);
    }
  }
  if (inCode) flushCode();
  flushPlain();
  return html.join("") || escapeHtml(text);
}

function renderMarkdownBlocks(lines: string[]): string {
  const html: string[] = [];
  let paragraph: string[] = [];
  let listOpen = false;

  const closeParagraph = () => {
    if (!paragraph.length) return;
    html.push(`<p>${paragraph.join("<br>")}</p>`);
    paragraph = [];
  };
  const closeList = () => {
    if (!listOpen) return;
    html.push("</ul>");
    listOpen = false;
  };

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const trimmed = line.trim();
    if (!trimmed) {
      closeParagraph();
      closeList();
      continue;
    }
    if (isMarkdownTableRow(line) && index + 1 < lines.length && isMarkdownTableSeparator(lines[index + 1])) {
      closeParagraph();
      closeList();
      const tableRows = [line, lines[index + 1]];
      index += 2;
      while (index < lines.length && isMarkdownTableRow(lines[index])) {
        tableRows.push(lines[index]);
        index += 1;
      }
      index -= 1;
      html.push(renderMarkdownTable(tableRows));
      continue;
    }
    const heading = trimmed.match(/^(#{1,3})\s+(.+)$/);
    if (heading) {
      closeParagraph();
      closeList();
      const level = Math.min(3, heading[1].length);
      html.push(`<h${level}>${renderInlineMarkdown(escapeHtml(heading[2]))}</h${level}>`);
      continue;
    }
    const bullet = trimmed.match(/^[-*]\s+(.+)$/);
    if (bullet) {
      closeParagraph();
      if (!listOpen) {
        html.push("<ul>");
        listOpen = true;
      }
      html.push(`<li>${renderInlineMarkdown(escapeHtml(bullet[1]))}</li>`);
      continue;
    }
    closeList();
    paragraph.push(renderInlineMarkdown(escapeHtml(line)));
  }

  closeParagraph();
  closeList();
  return html.join("");
}

function renderInlineMarkdown(escapedText: string): string {
  return escapedText
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>')
    .replace(/\[([^\]]+)\]\((\/[^)\s]+)\)/g, '<span class="markdown-path" title="$2">$1</span>');
}

function markdownTableCells(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => renderInlineMarkdown(escapeHtml(cell.trim())));
}

function isMarkdownTableSeparator(line: string): boolean {
  return /^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(line.trim());
}

function isMarkdownTableRow(line: string): boolean {
  return line.trim().includes("|") && !isMarkdownTableSeparator(line);
}

function renderMarkdownTable(rows: string[]): string {
  const header = markdownTableCells(rows[0]);
  const bodyRows = rows.slice(2).map(markdownTableCells);
  const head = `<thead><tr>${header.map((cell) => `<th>${cell}</th>`).join("")}</tr></thead>`;
  const body = bodyRows.length
    ? `<tbody>${bodyRows.map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody>`
    : "";
  return `<div class="markdown-table-scroll"><table>${head}${body}</table></div>`;
}

function renderToolBlock(block: JsonRecord): string {
  const name = textValue(block.name) || textValue(block.tool_name) || textValue(block.type) || "tool";
  const body = block.input ?? block.content ?? block.output ?? block.result ?? block.error;
  const rendered = contentText(body).trim();
  return `${name}${rendered ? `\n${rendered}` : ""}`;
}

function contentText(content: unknown): string {
  if (typeof content === "string") return content;
  if (content === null || content === undefined) return "";
  if (Array.isArray(content)) {
    return content.map(contentBlockText).filter(Boolean).join("\n");
  }
  if (isRecord(content)) return JSON.stringify(content, null, 2);
  return String(content);
}

function contentBlockText(block: unknown): string {
  if (typeof block === "string") return block;
  if (!isRecord(block)) return "";
  const type = textValue(block.type);
  if (type === "thinking" && !block.thinking) return "";
  if (type === "tool_use" || type === "tool_result") return renderToolBlock(block);
  return contentText(block.text ?? block.content ?? block.output ?? block.input ?? block.thinking);
}

function isRecord(value: unknown): value is JsonRecord {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function textValue(value: unknown): string {
  return typeof value === "string" ? value : "";
}

const APPROVAL_ACTIONS: Array<{ decision: ApprovalDecision; label: string; aliases: string[] }> = [
  { decision: "accept", label: "Approve", aliases: ["approve", "allow"] },
  { decision: "acceptForSession", label: "Session", aliases: ["approve_for_session", "approveForSession", "allowForSession"] },
  { decision: "decline", label: "Deny", aliases: ["deny", "reject"] },
  { decision: "cancel", label: "Abort", aliases: ["abort"] },
];

function approvalActions(approval: ApprovalItem): Array<{ decision: ApprovalDecision; label: string }> {
  if (!Array.isArray(approval.options)) {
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
