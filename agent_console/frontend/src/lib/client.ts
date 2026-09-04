import type {
  ApprovalRequest,
  FleetWorkspace,
  HostConfig,
  HostSession,
  IdeaScoutJob,
  IdeaScoutCodexPdfRecoveryTask,
  IdeaScoutPaperDetail,
  IdeaScoutZoteroLocalPdfReport,
  IdeaScoutZoteroPdfBridgeStatus,
  IdeaScoutZoteroSyncReport,
  IdeaScoutZoteroWriteSettings,
  IdeaScoutWorkspace,
  ManagerState,
  OvernightPolicy,
  OvernightSession,
  ResearchProject,
  ResearchProjectDetail,
  ResearchServer,
  ResearchWorkspace,
  SessionTimelineResponse,
  SessionWorkspace,
  SnapshotResponse,
  NoteRevisionProposal,
  VideoGenerationOptions,
  VideoGenerationPayload,
  VideoGenerationTask,
  VideoLearningLibrary,
  VideoLearningMessage,
  VideoLearningSession,
  VideoNotesModuleStatus,
  BiliNoteSettings,
  BiliNoteCookieSetting,
} from "./types";

interface OvernightResponse {
  policy: OvernightPolicy;
  session: OvernightSession | null;
}

export const SESSION_TIMELINE_PAGE_SIZE = 160;

export class CliDeckError extends Error {
  constructor(message: string, public readonly status = 0) {
    super(message);
    this.name = "CliDeckError";
  }
}

export function appBasePath(): string {
  const configured = String(window.__CLIDECK_BASE__ || "").replace(/\/$/, "");
  if (configured && configured !== "/__CLIDECK_RUNTIME_BASE__") return configured;
  return window.location.pathname === "/agent-console" || window.location.pathname.startsWith("/agent-console/")
    ? "/agent-console"
    : "";
}

export function classicConsoleUrl(): string {
  return `${appBasePath()}/classic` || "/classic";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const hasFormBody = typeof FormData !== "undefined" && init?.body instanceof FormData;
  const response = await fetch(`${appBasePath()}${path}`, {
    ...init,
    headers: {
      Accept: "application/json",
      ...(init?.body && !hasFormBody ? { "Content-Type": "application/json" } : {}),
      ...init?.headers,
    },
  });
  if (!response.ok) {
    let detail = "";
    try {
      const payload = await response.json() as { detail?: unknown };
      detail = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail || "");
    } catch {
      detail = await response.text();
    }
    throw new CliDeckError(detail || `${response.status} ${response.statusText}`, response.status);
  }
  return response.json() as Promise<T>;
}

async function optional<T>(promise: Promise<T>, fallback: T): Promise<T> {
  try {
    return await promise;
  } catch {
    return fallback;
  }
}

export const fleetGateway = {
  async workspace(refresh = false): Promise<FleetWorkspace> {
    const [snapshot, hosts, settings] = await Promise.all([
      request<SnapshotResponse>(`/api/snapshot${refresh ? "?refresh=1" : ""}`),
      request<{ hosts: HostConfig[] }>("/api/hosts"),
      request<{ desktop_notifications_enabled: boolean }>("/api/settings"),
    ]);
    return {
      ...snapshot,
      configuredHosts: hosts.hosts || [],
      desktopNotificationsEnabled: Boolean(settings.desktop_notifications_enabled),
    };
  },

  saveHost(payload: object) {
    return request<{ hosts: HostConfig[] }>("/api/hosts", { method: "POST", body: JSON.stringify(payload) });
  },

  deleteHost(hostId: string) {
    return request<{ hosts: HostConfig[] }>(`/api/hosts/${encodeURIComponent(hostId)}`, { method: "DELETE" });
  },

  discoverHosts() {
    return request<{ hosts: Array<Record<string, unknown>> }>("/api/vscode-hosts");
  },

  startSession(hostId: string, cwd: string, screenName: string) {
    return request<Record<string, unknown>>(`/api/hosts/${encodeURIComponent(hostId)}/screen-session`, {
      method: "POST",
      body: JSON.stringify({ cwd: cwd || "~", screen_name: screenName || undefined }),
    });
  },

  saveNotifications(enabled: boolean) {
    return request<{ desktop_notifications_enabled: boolean }>("/api/settings", {
      method: "POST",
      body: JSON.stringify({ desktop_notifications_enabled: enabled }),
    });
  },

  testNotification() {
    return request<Record<string, unknown>>("/api/notifications/test", { method: "POST", body: JSON.stringify({}) });
  },

  pairing() {
    return request<{ qr_svg: string; name: string; host: string; port: number; token_preview?: string }>("/api/mobile/pairing");
  },
};

export const videoNotesGateway = {
  status() {
    return request<{ module: VideoNotesModuleStatus }>("/api/video-notes/status");
  },

  start() {
    return request<{ module: VideoNotesModuleStatus }>("/api/video-notes/start", {
      method: "POST",
      body: "{}",
    });
  },

  startEngine() {
    return request<{ module: VideoNotesModuleStatus }>("/api/video-learning/generation/start", {
      method: "POST",
      body: "{}",
    });
  },

  settings() {
    return request<{ settings: BiliNoteSettings }>("/api/video-learning/settings");
  },

  updateRuntime(dataRoot: string) {
    return request<{ runtime: { ok: boolean; data_root: string; restart_required: boolean } }>("/api/video-learning/settings/runtime", {
      method: "PUT",
      body: JSON.stringify({ data_root: dataRoot }),
    });
  },

  saveProvider(payload: Record<string, unknown>) {
    return request<{ provider: unknown }>("/api/video-learning/settings/providers", { method: "POST", body: JSON.stringify(payload) });
  },

  testProvider(payload: Record<string, unknown>) {
    return request<{ test: { ok: boolean } }>("/api/video-learning/settings/providers/test", { method: "POST", body: JSON.stringify(payload) });
  },

  deleteProvider(providerId: string) {
    return request<{ provider: unknown }>(`/api/video-learning/settings/providers/${encodeURIComponent(providerId)}`, { method: "DELETE" });
  },

  createModel(providerId: string, modelName: string) {
    return request<{ model: unknown }>("/api/video-learning/settings/models", { method: "POST", body: JSON.stringify({ provider_id: providerId, model_name: modelName }) });
  },

  deleteModel(modelId: number | string) {
    return request<{ model: unknown }>(`/api/video-learning/settings/models/${encodeURIComponent(String(modelId))}`, { method: "DELETE" });
  },

  saveCookie(platform: string, cookie: string) {
    return request<{ cookie: BiliNoteCookieSetting }>(`/api/video-learning/settings/cookies/${encodeURIComponent(platform)}`, { method: "PUT", body: JSON.stringify({ cookie }) });
  },

  settingsHealth() {
    return request<{ health: Record<string, unknown> }>("/api/video-learning/settings/health");
  },

  generationOptions() {
    return request<{ options: VideoGenerationOptions }>("/api/video-learning/generation/options");
  },

  uploadVideo(file: File) {
    const body = new FormData();
    body.append("file", file);
    return request<{ upload: { url: string; filename: string; stored_name: string; size: number } }>(
      "/api/video-learning/generation/upload",
      { method: "POST", body },
    );
  },

  createGenerationTask(payload: VideoGenerationPayload) {
    return request<{ task: VideoGenerationTask }>("/api/video-learning/generation/tasks", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  generationTask(taskId: string) {
    return request<{ task: VideoGenerationTask }>(
      `/api/video-learning/generation/tasks/${encodeURIComponent(taskId)}`,
    );
  },

  retryGenerationTask(taskId: string, payload: VideoGenerationPayload) {
    return request<{ task: VideoGenerationTask }>(
      `/api/video-learning/generation/tasks/${encodeURIComponent(taskId)}/retry`,
      { method: "POST", body: JSON.stringify(payload) },
    );
  },

  library() {
    return request<VideoLearningLibrary>("/api/video-learning/library");
  },

  session(sessionId: string, versionId = "") {
    const query = versionId ? `?version_id=${encodeURIComponent(versionId)}` : "";
    return request<{ session: VideoLearningSession }>(`/api/video-learning/sessions/${encodeURIComponent(sessionId)}${query}`);
  },

  chat(sessionId: string, payload: { at_seconds: number; question: string; include_frame?: boolean; provider_id?: string; model_name?: string; version_id?: string }, signal?: AbortSignal) {
    return request<{ user_message: VideoLearningMessage; assistant_message: VideoLearningMessage; revision: NoteRevisionProposal | null }>(
      `/api/video-learning/sessions/${encodeURIComponent(sessionId)}/chat`,
      { method: "POST", body: JSON.stringify(payload), signal },
    );
  },

  applyRevision(sessionId: string, revisionId: string) {
    return request<{ revision: NoteRevisionProposal; session: VideoLearningSession }>(
      `/api/video-learning/sessions/${encodeURIComponent(sessionId)}/revisions/${encodeURIComponent(revisionId)}/apply`,
      { method: "POST", body: "{}" },
    );
  },

  dismissRevision(sessionId: string, revisionId: string) {
    return request<{ revision: NoteRevisionProposal }>(
      `/api/video-learning/sessions/${encodeURIComponent(sessionId)}/revisions/${encodeURIComponent(revisionId)}/dismiss`,
      { method: "POST", body: "{}" },
    );
  },

  mediaUrl(sessionId: string) {
    return `${appBasePath()}/api/video-learning/sessions/${encodeURIComponent(sessionId)}/media`;
  },

  frameUrl(sessionId: string, frameId: string) {
    return `${appBasePath()}/api/video-learning/sessions/${encodeURIComponent(sessionId)}/frames/${encodeURIComponent(frameId)}`;
  },
};

export const researchGateway = {
  async listProjects(): Promise<ResearchProject[]> {
    const payload = await request<{ projects: ResearchProject[] }>("/api/research/projects");
    return payload.projects || [];
  },

  async workspace(projectId: string): Promise<ResearchWorkspace> {
    const encoded = encodeURIComponent(projectId);
    const [detail, projects, servers, overnight, managerPayload, approvalsPayload, timelinePayload] = await Promise.all([
      request<ResearchProjectDetail>(`/api/research/projects/${encoded}`),
      this.listProjects(),
      optional(request<{ servers: ResearchServer[] }>("/api/research/servers"), { servers: [] }),
      optional(request<OvernightResponse>(`/api/research/projects/${encoded}/overnight`), null),
      optional(request<{ manager: ManagerState }>(`/api/research/projects/${encoded}/manager`), { manager: null as unknown as ManagerState }),
      optional(request<{ approvals: ApprovalRequest[] }>(`/api/research/projects/${encoded}/manager/approvals`), { approvals: [] }),
      optional(request<{ timeline: unknown[] }>(`/api/research/projects/${encoded}/manager/timeline?limit=40`), { timeline: [] }),
    ]);
    const manager = managerPayload.manager || detail.manager || null;
    return {
      detail: { ...detail, manager },
      projects,
      servers: servers.servers || [],
      overnight,
      manager,
      approvals: approvalsPayload.approvals || manager?.approvals || [],
      managerTimeline: timelinePayload.timeline || manager?.timeline || [],
    };
  },

  createProject(title: string, localRoot: string) {
    return request<{ project: ResearchProject; created: boolean }>("/api/research/projects", {
      method: "POST",
      body: JSON.stringify({ title, local_root: localRoot }),
    });
  },

  sendMessage(project: ResearchProject, runId: string | null | undefined, message: string, permissionProfile: string) {
    return request<ResearchProjectDetail>("/api/research/projects/chat", {
      method: "POST",
      body: JSON.stringify({
        project_id: project.id,
        run_id: runId || "",
        title: project.title,
        message,
        permission_profile: permissionProfile,
        orchestration_mode: project.orchestration_mode || "suggest_next",
        use_aris_manager: true,
        auto_reconcile_manager: true,
      }),
    });
  },

  monitor(projectId: string) {
    return request<ResearchProjectDetail>(`/api/research/projects/${encodeURIComponent(projectId)}/monitor`, { method: "POST", body: "{}" });
  },

  reconcile(projectId: string) {
    return request<ResearchProjectDetail>(`/api/research/projects/${encodeURIComponent(projectId)}/manager/reconcile`, { method: "POST", body: "{}" });
  },

  interrupt(projectId: string) {
    return request<{ manager: ManagerState }>(`/api/research/projects/${encodeURIComponent(projectId)}/manager/interrupt`, { method: "POST", body: "{}" });
  },

  resolveApproval(projectId: string, approvalId: string, decision: string) {
    return request<{ approvals: ApprovalRequest[]; manager: ManagerState }>(`/api/research/projects/${encodeURIComponent(projectId)}/manager/approvals/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      body: JSON.stringify({ decision }),
    });
  },

  confirmAction(projectId: string, actionId: string, permissionProfile: string) {
    return request<ResearchProjectDetail>(`/api/research/projects/${encodeURIComponent(projectId)}/actions/confirm`, {
      method: "POST",
      body: JSON.stringify({ action_id: actionId, permission_profile: permissionProfile }),
    });
  },

  overnightAction(projectId: string, action: "start" | "pause" | "resume" | "stop", policy?: OvernightPolicy) {
    return request<OvernightResponse>(`/api/research/projects/${encodeURIComponent(projectId)}/overnight/${action}`, {
      method: "POST",
      body: JSON.stringify(action === "start" ? { policy } : {}),
    });
  },

  inspectServer(projectId: string, serverId: string) {
    return request<Record<string, unknown>>(`/api/research/projects/${encodeURIComponent(projectId)}/servers/${encodeURIComponent(serverId)}/inspect`, { method: "POST", body: "{}" });
  },

  prepareServer(projectId: string, serverId: string) {
    return request<Record<string, unknown>>(`/api/research/projects/${encodeURIComponent(projectId)}/servers/${encodeURIComponent(serverId)}/prepare`, { method: "POST", body: "{}" });
  },

  prepareAll(projectId: string) {
    return request<Record<string, unknown>>(`/api/research/projects/${encodeURIComponent(projectId)}/prepare`, { method: "POST", body: "{}" });
  },

  saveManagerSettings(projectId: string, payload: Record<string, unknown>) {
    return request<{ manager: ManagerState }>(`/api/research/projects/${encodeURIComponent(projectId)}/manager/settings`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  saveServer(payload: Record<string, unknown>) {
    return request<{ servers: ResearchServer[] }>("/api/research/servers", { method: "POST", body: JSON.stringify(payload) });
  },

  deleteServer(serverId: string) {
    return request<{ servers: ResearchServer[] }>(`/api/research/servers/${encodeURIComponent(serverId)}`, { method: "DELETE" });
  },

  probeServers(projectId?: string) {
    return request<Record<string, unknown>>("/api/research/servers/probe", { method: "POST", body: JSON.stringify({ project_id: projectId }) });
  },
};

export const ideaScoutGateway = {
  workspace(filters: { libraryId?: string; query?: string; priority?: string; sort?: string; topic?: string; limit?: number } = {}) {
    const params = new URLSearchParams();
    if (filters.libraryId) params.set("library_id", filters.libraryId);
    if (filters.query) params.set("q", filters.query);
    if (filters.priority) params.set("priority", filters.priority);
    if (filters.sort) params.set("sort", filters.sort);
    if (filters.topic) params.set("topic", filters.topic);
    if (filters.limit) params.set("limit", String(filters.limit));
    return request<IdeaScoutWorkspace>(`/api/idea-scout/workspace?${params.toString()}`);
  },

  startJob(payload: Record<string, unknown>) {
    return request<{ job: IdeaScoutJob }>("/api/idea-scout/jobs", { method: "POST", body: JSON.stringify(payload) });
  },

  zoteroSettings() {
    return request<{ settings: IdeaScoutZoteroWriteSettings }>("/api/idea-scout/zotero/settings");
  },

  saveZoteroSettings(payload: { library_id: string; api_key: string; library_type?: "user" | "group" }) {
    return request<{ settings: IdeaScoutZoteroWriteSettings }>("/api/idea-scout/zotero/settings", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  clearZoteroSettings() {
    return request<{ settings: IdeaScoutZoteroWriteSettings }>("/api/idea-scout/zotero/settings", {
      method: "DELETE",
    });
  },

  zoteroLocalPdfStatus() {
    return request<{ bridge: IdeaScoutZoteroPdfBridgeStatus }>("/api/idea-scout/zotero/local-pdf");
  },

  configureZoteroLocalPdf(downloadRoot: string) {
    return request<{ bridge: IdeaScoutZoteroPdfBridgeStatus }>("/api/idea-scout/zotero/local-pdf/settings", {
      method: "POST",
      body: JSON.stringify({ download_root: downloadRoot }),
    });
  },

  installZoteroLocalPdfBridge() {
    return request<{ bridge: IdeaScoutZoteroPdfBridgeStatus }>("/api/idea-scout/zotero/local-pdf/install", {
      method: "POST",
      body: "{}",
    });
  },

  job(jobId: string) {
    return request<{ job: IdeaScoutJob }>(`/api/idea-scout/jobs/${encodeURIComponent(jobId)}`);
  },

  article(libraryId: string, articleId: number) {
    return request<{ paper: IdeaScoutPaperDetail }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/articles/${encodeURIComponent(String(articleId))}`);
  },

  analyze(libraryId: string, articleId: number, force = false) {
    return request<{ job: IdeaScoutJob }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/articles/${encodeURIComponent(String(articleId))}/analysis?force=${force ? "true" : "false"}`, {
      method: "POST",
      body: "{}",
    });
  },

  topicMap(libraryId: string, force = false) {
    return request<{ cached: boolean; topic_map: IdeaScoutWorkspace["topic_map"] }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/topic-map?force=${force ? "true" : "false"}`, {
      method: "POST",
      body: "{}",
    });
  },

  citationMap(libraryId: string, force = false) {
    return request<{ cached: boolean; topic_map: IdeaScoutWorkspace["topic_map"] }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/citation-map?force=${force ? "true" : "false"}`, {
      method: "POST",
      body: "{}",
    });
  },

  syncZoteroCollection(libraryId: string, collectionName: string, confirm = false) {
    return request<{ sync: IdeaScoutZoteroSyncReport }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/knowledge/zotero-sync`, {
      method: "POST",
      body: JSON.stringify({ collection_name: collectionName, confirm }),
    });
  },

  syncZoteroLocalPdfs(libraryId: string, confirm = false) {
    return request<{ sync: IdeaScoutZoteroLocalPdfReport }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/knowledge/zotero-local-pdf`, {
      method: "POST",
      body: JSON.stringify({ confirm }),
    });
  },

  startCodexPdfRecovery(libraryId: string, confirm = false) {
    return request<{ task: IdeaScoutCodexPdfRecoveryTask }>(`/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/knowledge/codex-pdf-recovery`, {
      method: "POST",
      body: JSON.stringify({ confirm }),
    });
  },
};

export const sessionGateway = {
  timeline(key: string, before?: number) {
    const suffix = before == null ? "" : `&before=${encodeURIComponent(String(before))}`;
    return request<SessionTimelineResponse>(`/api/sessions/${encodeURIComponent(key)}/timeline?limit=${SESSION_TIMELINE_PAGE_SIZE}${suffix}`);
  },

  async workspace(key: string, before?: number): Promise<SessionWorkspace> {
    const detail = await this.timeline(key, before);
    const approvals = await optional(request<{ approvals: ApprovalRequest[] }>(`/api/sessions/${encodeURIComponent(key)}/approvals`), { approvals: [] });
    return { detail, approvals: approvals.approvals || [] };
  },

  send(session: HostSession, text: string) {
    let suffix = "/local-codex-prompt";
    if (session.screen_session) suffix = "/screen-input";
    else if (session.host_id === "local" && session.tmux_pane) suffix = "/local-input";
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(session.key)}${suffix}`, {
      method: "POST",
      body: JSON.stringify({ text }),
    });
  },

  interrupt(key: string) {
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(key)}/interrupt`, { method: "POST", body: "{}" });
  },

  resolveApproval(key: string, approvalId: string, decision: string) {
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(key)}/approvals/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      body: JSON.stringify({ decision }),
    });
  },

  assignScreen(key: string, screenSession: string) {
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(key)}/screen-assignment`, {
      method: "POST",
      body: JSON.stringify({ screen_session: screenSession }),
    });
  },

  screenKey(key: string, action: string) {
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(key)}/screen-key`, {
      method: "POST",
      body: JSON.stringify({ action }),
    });
  },

  openLocalResume(key: string) {
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(key)}/local-resume`, { method: "POST", body: "{}" });
  },

  resumeRemote(key: string) {
    return request<Record<string, unknown>>(`/api/sessions/${encodeURIComponent(key)}/remote-resume`, { method: "POST", body: "{}" });
  },
};
