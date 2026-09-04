export type SessionStatus = "running" | "waiting" | "idle" | "stale" | "completed" | string;

export interface VideoNotesModuleStatus {
  engine_available?: boolean;
  engine_ready?: boolean;
  available: boolean;
  ready: boolean;
  running: boolean;
  starting: boolean;
  backend_running: boolean;
  frontend_running: boolean;
  root: string;
  backend_url: string;
  frontend_url: string;
  backend_port: number;
  frontend_port: number;
  python_executable: string;
  history_count: number;
  note_output_dir: string;
  capabilities: string[];
  reason: string;
  launched?: string[];
  logs: { backend: string; frontend: string };
  runtime_mode?: "bundled" | "external" | string;
  code_root?: string;
  data_root?: string;
  dependency_status?: {
    missing_python_packages: string[];
    ffmpeg_available: boolean;
    port_available: boolean;
    action: string;
    data_root?: string;
  };
}

export interface BiliNoteProviderSetting {
  id: string;
  name: string;
  logo?: string;
  type?: string;
  enabled?: number;
  base_url?: string;
  api_key_configured: boolean;
  api_key_preview: string;
}

export interface BiliNoteCookieSetting {
  platform: string;
  cookie_configured: boolean;
  cookie_preview: string;
}

export interface BiliNoteSettings {
  providers: BiliNoteProviderSetting[];
  models: Array<{ id: number | string; provider_id: string; model_name: string }>;
  cookies: Record<string, BiliNoteCookieSetting>;
  runtime: {
    mode: string;
    code_root: string;
    data_root: string;
    note_output_dir: string;
    backend_port?: number;
    restart_required: boolean;
  };
  health: Record<string, unknown>;
}

export interface VideoGenerationChoice {
  value: string;
  label: string;
  hint: string;
}

export interface VideoGenerationOptions {
  platforms: VideoGenerationChoice[];
  qualities: VideoGenerationChoice[];
  styles: VideoGenerationChoice[];
  formats: VideoGenerationChoice[];
  models: VideoLearningModelOption[];
  defaults: {
    platform: string;
    quality: string;
    style: string;
    format: string[];
    video_understanding: boolean;
    video_interval: number;
    grid_size: [number, number];
  };
}

export interface VideoGenerationPayload {
  video_url: string;
  platform: string;
  quality: string;
  model_name: string;
  provider_id: string;
  format: string[];
  style: string;
  extras: string;
  video_understanding: boolean;
  video_interval: number;
  grid_size: [number, number];
}

export type VideoGenerationStatus =
  | "PENDING"
  | "PARSING"
  | "DOWNLOADING"
  | "TRANSCRIBING"
  | "SUMMARIZING"
  | "FORMATTING"
  | "SAVING"
  | "SUCCESS"
  | "FAILED";

export interface VideoGenerationTask {
  task_id: string;
  status: VideoGenerationStatus;
  message: string;
  result?: Record<string, unknown> | null;
  request?: VideoGenerationPayload;
}

export interface VideoLearningSessionSummary {
  id: string;
  title: string;
  duration: number;
  platform: string;
  video_id: string;
  source_url: string;
  cover_url: string;
  updated_at: number;
  local_media_available: boolean;
  local_media_kind: "video" | "audio" | "";
  embed_url: string;
  description: string;
  transcript_language: string;
  version_count: number;
}

export interface TranscriptSegment {
  start: number;
  end: number;
  text: string;
}

export interface NoteChapter {
  id: string;
  title: string;
  start_seconds: number;
  content: string;
  order: number;
}

export interface VideoLearningMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  understanding?: string;
  at_seconds: number;
  created_at: number;
  revision_id?: string;
  version_id: string;
  context?: {
    frame?: {
      id: string;
      url: string;
      at_seconds: number;
      source: "exact_frame" | "nearby_note_screenshot" | string;
    } | null;
    transcript: TranscriptSegment[];
    start_seconds: number;
    end_seconds: number;
    chapter_id: string;
    chapter_title: string;
    notes?: Array<Pick<NoteChapter, "id" | "title" | "start_seconds">>;
    note_version?: string;
    version_id?: string;
  };
}

export interface NoteRevisionProposal {
  id: string;
  action: "append" | "insert_after" | "replace";
  chapter_id: string;
  chapter_title: string;
  heading: string;
  content: string;
  /** Exact note excerpt selected by the model for insert/replace placement. */
  anchor?: string;
  reason: string;
  status: "proposed" | "applied" | "dismissed";
  source_message_id: string;
  at_seconds: number;
  created_at: number;
  applied_at?: number;
  dismissed_at?: number;
  version_id: string;
}

export interface NoteVersionSummary {
  id: string;
  label: string;
  created_at: string;
  updated_at: number;
  model_name: string;
  style: string;
  source: "bilinote" | "clideck" | string;
  edited: boolean;
  revision_count: number;
}

export interface VideoLearningModelOption {
  provider_id: string;
  provider_name: string;
  model_name: string;
}

export interface VideoLearningSession extends VideoLearningSessionSummary {
  markdown: string;
  chapters: NoteChapter[];
  transcript: TranscriptSegment[];
  messages: VideoLearningMessage[];
  revisions: NoteRevisionProposal[];
  model_options: VideoLearningModelOption[];
  selected_version_id: string;
  versions: NoteVersionSummary[];
}

export interface VideoLearningLibrary {
  sessions: VideoLearningSessionSummary[];
  count: number;
  module: VideoNotesModuleStatus;
}

export interface CollectorError {
  host_id: string;
  message: string;
  kind: string;
}

export interface HostSession {
  key: string;
  host_id: string;
  platform: string;
  source: string;
  status: SessionStatus;
  confidence: string;
  evidence?: string[];
  session_id?: string | null;
  cwd?: string | null;
  project_name?: string | null;
  last_event?: string | null;
  last_prompt?: string | null;
  last_response?: string | null;
  model?: string | null;
  pid?: number | null;
  tty?: string | null;
  tmux_session?: string | null;
  tmux_window?: string | null;
  tmux_pane?: string | null;
  screen_session?: string | null;
  transcript_path?: string | null;
  transcript_mtime_ms?: number | null;
  resume_command?: string | null;
}

export interface ScreenSession {
  screen_session?: string;
  name?: string;
  session?: string;
  state?: string;
  cwd?: string;
  project_name?: string;
  command?: string;
  pid?: number;
  [key: string]: unknown;
}

export interface HostSnapshot {
  host_id: string;
  host_label: string;
  collected_at_ms: number;
  enable_actions?: boolean;
  sessions: HostSession[];
  screen_sessions: ScreenSession[];
  errors: CollectorError[];
}

export interface SnapshotResponse {
  hosts: HostSnapshot[];
  counts: Record<string, number>;
  last_refresh_ms: number | null;
}

export interface HostConfig {
  id: string;
  label: string;
  type: string;
  ssh?: string | null;
  root?: string | null;
  has_password?: boolean;
  enable_actions: boolean;
  poll_interval_seconds?: number;
  connect_timeout_seconds?: number;
  command_timeout_seconds?: number;
}

export interface FleetWorkspace extends SnapshotResponse {
  configuredHosts: HostConfig[];
  desktopNotificationsEnabled: boolean;
}

export interface ResearchIntent {
  direction: string;
  constraints: string[];
  preferred_workflows: string[];
  open_questions: string[];
}

export interface ResearchProject {
  id: string;
  title: string;
  active_run_id?: string | null;
  intent?: ResearchIntent;
  orchestration_mode?: string;
  aris_manager_thread_id?: string | null;
  aris_manager_last_turn_id?: string | null;
  aris_manager_model?: string | null;
  aris_manager_effort?: string | null;
  aris_manager_access_mode?: string;
  aris_manager_approval_policy?: string;
  memory_summary?: string;
  created_at?: string;
  updated_at?: string;
  workspace?: LocalWorkspace | null;
}

export interface ResearchRun {
  id: string;
  title: string;
  objective: string;
  status: string;
  permission_profile: string;
  updated_at?: string;
}

export interface LocalWorkspace {
  id: string;
  project_id: string;
  local_root: string;
  git_root?: string | null;
  git_remote?: string | null;
  git_branch?: string | null;
  git_commit?: string | null;
  dirty?: boolean;
  inspection_error?: string | null;
}

export interface ResearchMessage {
  id?: string;
  role?: string;
  kind?: string;
  text?: string;
  content?: unknown;
  message?: unknown;
  created_at?: string;
  [key: string]: unknown;
}

export interface ResearchAction {
  id: string;
  action: string;
  title: string;
  reason?: string;
  status: string;
  safe_auto?: boolean;
  requires_confirmation?: boolean;
  risk?: string;
  server_id?: string | null;
  shard_id?: string | null;
  payload?: Record<string, unknown>;
  error?: string | null;
}

export interface ResearchShard {
  id: string;
  title: string;
  phase: string;
  status: string;
  risk?: string;
  server_id?: string | null;
  artifact_status?: string;
  expected_artifacts?: string[];
  last_error?: string | null;
}

export interface ServerReadiness {
  project_id: string;
  server_id: string;
  remote_workspace: string;
  status: string;
  code_status: string;
  data_status: string;
  env_status: string;
  smoke_status: string;
  last_error?: string | null;
  updated_at?: string;
}

export interface ResearchServer {
  id: string;
  label: string;
  ssh: string;
  remote_cwd: string;
  has_password?: boolean;
  permission_ceiling: string;
  permission_inherits_project?: boolean;
  allow_full_access_codex?: boolean;
  max_concurrent_shards: number;
  tags: string[];
  enabled: boolean;
}

export interface ResourceSnapshot {
  server_id: string;
  server_label: string;
  online: boolean;
  disk_free_gb?: number | null;
  gpus?: Array<{ name?: string; memory_total_mb?: number; memory_free_mb?: number; utilization_gpu?: number }>;
  probe_status: string;
  error?: string | null;
}

export interface OvernightPolicy {
  duration_hours: number;
  max_iterations: number;
  poll_interval_seconds: number;
  max_actions_per_tick: number;
  max_consecutive_failures: number;
  max_no_progress_rounds: number;
  auto_full_access: boolean;
  snapshot_each_round: boolean;
}

export interface OvernightSession {
  id: string;
  project_id: string;
  status: string;
  policy: OvernightPolicy;
  started_at: string;
  ends_at: string;
  iteration: number;
  last_action?: string;
  last_error?: string | null;
  stop_reason?: string | null;
}

export interface ManagerState {
  mode?: string;
  thread_id?: string;
  last_turn_id?: string | null;
  active?: boolean;
  active_turn_id?: string | null;
  status?: string;
  model?: string | null;
  effort?: string | null;
  cwd?: string | null;
  approvals?: ApprovalRequest[];
  timeline?: unknown[];
}

export interface ApprovalRequest {
  id: string;
  method?: string;
  title?: string;
  reason?: string;
  params?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface ResearchProjectDetail {
  project: ResearchProject;
  run: ResearchRun | null;
  messages: ResearchMessage[];
  intent?: ResearchIntent | null;
  events?: unknown[];
  shards: ResearchShard[];
  resource_snapshots: ResourceSnapshot[];
  workspace?: LocalWorkspace | null;
  readiness: ServerReadiness[];
  next_actions: Array<Record<string, unknown>>;
  actions: ResearchAction[];
  pending_actions: ResearchAction[];
  memory?: Record<string, unknown> | null;
  manager?: ManagerState | null;
  dataset_plans?: Array<Record<string, unknown>>;
  code_snapshot?: Record<string, unknown> | null;
  code_snapshots?: Array<Record<string, unknown>>;
  [key: string]: unknown;
}

export interface ResearchWorkspace {
  detail: ResearchProjectDetail;
  projects: ResearchProject[];
  servers: ResearchServer[];
  overnight: { policy: OvernightPolicy; session: OvernightSession | null } | null;
  manager: ManagerState | null;
  approvals: ApprovalRequest[];
  managerTimeline: unknown[];
}

export interface IdeaScoutLibrary {
  library_id: string;
  display_name: string;
  description: string;
  created_at: string;
  profile_name: string;
  preset: string;
  sources: string[];
  article_count: number;
  keep_count: number;
  diagnostics: {
    raw_rows?: number | null;
    deduped_rows?: number | null;
    kept?: number | null;
    by_source?: Record<string, number>;
    citation_expansion?: Record<string, unknown>;
  };
}

export interface IdeaScoutPaper {
  id: number;
  title: string;
  abstract: string;
  authors: string[];
  year?: number | string | null;
  venue: string;
  url: string;
  priority: string;
  profile_name: string;
  idea_core: string;
  transferable_mechanism: string;
  fit_reason: string;
  risk_or_limitation: string;
  rank_score: number;
  score_overall_fit: number;
  score_theory_novelty: number;
  scores: Record<string, number>;
  topics: { id: string; label: string }[];
  fulltext_status: string;
  fulltext_source_type: string;
  fulltext_evidence_depth: string;
  fulltext_error: string;
  screening_basis: string;
  abstract_rank_score: number;
  fulltext_rank_score: number;
  fulltext_score_delta: number;
  fulltext_review_status: string;
  fulltext_review_source_type: string;
  fulltext_review_evidence_depth: string;
  fulltext_review_error: string;
  fulltext_review: Record<string, unknown>;
  analysis_status: string;
  analysis_generated_at: string;
  analysis_components: Record<string, unknown>;
  research_fields: Record<string, unknown>;
  reports: Record<string, boolean>;
  doi: string;
  arxiv_id: string;
  pdf_url: string;
  source: string;
  source_query: string;
  discovery_method: string;
  provenance: Array<Record<string, unknown>>;
  citation_count: number;
  knowledge: IdeaScoutPaperKnowledge;
  zotero?: IdeaScoutZoteroMatch;
}

export interface IdeaScoutPaperDetail extends IdeaScoutPaper {
  reports_markdown: Record<string, string>;
}

export interface IdeaScoutPaperKnowledge {
  metadata: boolean;
  abstract: boolean;
  pdf_source: boolean;
  fulltext: boolean;
  analysis: boolean;
  traceable: boolean;
  ai_ready: boolean;
  zotero_ready: boolean;
}

export interface IdeaScoutKnowledgeSummary {
  schema: string;
  library_id: string;
  paper_count: number;
  coverage: Record<"metadata" | "abstract" | "pdf_source" | "fulltext" | "analysis" | "traceable" | "ai_ready" | "zotero_ready", number>;
  formats: string[];
  bundle_contents: string[];
  zotero: {
    import_ready: number;
    format: string;
    live_sync: boolean;
  };
}

export interface IdeaScoutZoteroMatch {
  linked: boolean;
  article_id: number;
  key?: string;
  title?: string;
  match_kind?: "doi" | "arxiv" | "title" | string;
  zotero_uri?: string;
  has_pdf?: boolean;
  has_fulltext?: boolean;
  library_type?: "user" | "group" | string;
  library_remote_id?: string | number | null;
}

export interface IdeaScoutZoteroStatus {
  available: boolean;
  mode: "local_api" | "sqlite_snapshot" | "unavailable" | string;
  running: boolean;
  reason: string;
  database_path: string;
  stale_possible: boolean;
  item_count: number;
  attachment_count: number;
  fulltext_count: number;
  collection_count: number;
  collections: Array<{ key: string; name: string; parent_key: string; item_count: number }>;
  paper_count: number;
  matched_count: number;
  missing_count: number;
  matches: IdeaScoutZoteroMatch[];
  write_mode: string;
  can_write: boolean;
  write_configured?: boolean;
  write_reason?: string;
  web_library_type?: "user" | "group" | string;
  web_library_id?: string;
  credential_source?: "environment" | "local_settings" | string;
  credential_protection?: "windows_dpapi" | "restricted_file" | "environment" | string;
  credentials_persisted?: boolean;
  local_pdf_bridge?: IdeaScoutZoteroPdfBridgeStatus;
}

export interface IdeaScoutZoteroPdfBridgeStatus {
  available: boolean;
  running: boolean;
  configured: boolean;
  installed: boolean;
  registered: boolean;
  enabled: boolean;
  package_ready: boolean;
  manual_install_required: boolean;
  restart_required: boolean;
  version: string;
  capabilities?: string[];
  download_root: string;
  user_library_id: number;
  reason: string;
  plugin_path?: string;
}

export interface IdeaScoutZoteroWriteSettings {
  write_mode: string;
  can_write: boolean;
  write_configured: boolean;
  write_reason: string;
  web_library_type: "user" | "group" | string;
  web_library_id: string;
  credential_source: "environment" | "local_settings" | string;
  credential_protection: "windows_dpapi" | "restricted_file" | "environment" | string;
  credentials_persisted: boolean;
}

export interface IdeaScoutZoteroSyncReport {
  write_mode: string;
  can_write: boolean;
  write_configured: boolean;
  write_reason: string;
  dry_run: boolean;
  collection_name: string;
  collection_key: string;
  collection_uri: string;
  will_create_collection: boolean;
  created_collection: boolean;
  paper_count: number;
  matched_remote_count: number;
  matched_local_only_count: number;
  add_existing_count: number;
  create_count: number;
  unchanged_count: number;
  updated_item_count: number;
  created_item_count: number;
  pdf_source_count: number;
  pdf_already_linked_count: number;
  pdf_to_link_count: number;
  pdf_linked_count: number;
  pdf_missing_count: number;
  pdf_deferred_count: number;
  pdf_failed_count: number;
  failed_count: number;
  failures: Array<{ index: number; message: string }>;
  complete: boolean;
}

export interface IdeaScoutZoteroLocalPdfReport extends IdeaScoutZoteroPdfBridgeStatus {
  dry_run: boolean;
  library_id: string;
  library_name: string;
  collection_name: string;
  collection_key: string;
  collection_uri: string;
  will_create_collection: boolean;
  created_collection: boolean;
  paper_count: number;
  matched_item_count: number;
  create_item_count: number;
  add_to_collection_count: number;
  unchanged_item_count: number;
  created_item_count: number;
  added_to_collection_count: number;
  pdf_source_count: number;
  already_has_pdf_count: number;
  to_download_count: number;
  pdf_to_link_count: number;
  pdf_already_linked_count: number;
  missing_pdf_source_count: number;
  recovery_ready_count: number;
  downloaded_count: number;
  fallback_download_count: number;
  reused_file_count: number;
  linked_count: number;
  already_linked_count: number;
  failed_count: number;
  failures: Array<{ article_id: number; stage?: "download" | "zotero" | string; message: string }>;
  download_root: string;
  library_directory: string;
  complete: boolean;
}

export interface IdeaScoutCodexPdfRecoveryTask {
  dry_run: boolean;
  library_id: string;
  library_name: string;
  recovery_count: number;
  already_has_pdf_count: number;
  ready_on_disk_count: number;
  working_directory: string;
  manifest_path: string;
  result_path: string;
  launched: boolean;
  thread_id?: string;
  turn_id?: string | null;
  session_key?: string;
}

export interface IdeaScoutJob {
  job_id: string;
  kind: string;
  status: string;
  created_at: string;
  started_at: string;
  finished_at: string;
  error: string;
  log_tail: string;
  library_id: string;
  article_id?: number | null;
}

export interface IdeaScoutSourcePreset {
  label: string;
  description: string;
  sources: string[];
}

export interface IdeaScoutSourceItem {
  key: string;
  name: string;
  configured: boolean;
  state: string;
  badges: string[];
  hint: string;
}

export interface IdeaScoutSearchOptions {
  source_presets: IdeaScoutSourcePreset[];
  source_items: IdeaScoutSourceItem[];
  preset_limits: Record<string, { raw_collect_limit: number; prefilter_keep: number; score_top_k: number }>;
  codex_models: { value: string; label: string }[];
  default_codex_cmd: string;
  max_seed_file_mb: number;
}

export interface IdeaScoutTopicCluster {
  id: string;
  label: string;
  rationale: string;
  keywords: string[];
  article_ids: number[];
  article_count: number;
  keep_count: number;
  avg_rank: number;
  x: number;
  y: number;
  tone: number;
  node_size: number;
}

export interface IdeaScoutTopicPoint {
  id: number;
  cluster_id: string;
  cluster_tone: number;
  x: number;
  y: number;
  size: number;
  title: string;
  year?: number | string;
  venue: string;
  priority: string;
  rank_score: number;
}

export interface IdeaScoutTopicMap {
  summary: string;
  covered_article_count: number;
  clusters: IdeaScoutTopicCluster[];
  paper_points: IdeaScoutTopicPoint[];
  paper_links: { source_id: number; target_id: number; provider?: string }[];
  map_link_kind: "citation" | "fallback";
  citation_edge_count: number;
}

export interface IdeaScoutWorkspace {
  available: boolean;
  root: string;
  reason: string;
  libraries: IdeaScoutLibrary[];
  library: IdeaScoutLibrary | null;
  papers: IdeaScoutPaper[];
  jobs: IdeaScoutJob[];
  source_status?: Record<string, Record<string, unknown>>;
  search_options: IdeaScoutSearchOptions;
  topic_map: IdeaScoutTopicMap | null;
  knowledge: IdeaScoutKnowledgeSummary;
  zotero?: IdeaScoutZoteroStatus;
  counts: {
    total: number;
    keep: number;
    shown: number;
    matched?: number;
    average_rank?: number;
    top_rank?: number;
  };
}

export interface SessionTimelineResponse {
  session: HostSession;
  host: { id: string; label: string };
  timeline: unknown[];
  error?: string | null;
  next_before?: number | null;
  has_more?: boolean;
  terminal_capture?: string | null;
  terminal_error?: string | null;
}

export interface SessionWorkspace {
  detail: SessionTimelineResponse;
  approvals: ApprovalRequest[];
}

export interface ChatMessage {
  id: string;
  kind: "user" | "assistant" | "tool" | "system";
  label: string;
  text: string;
  createdAt?: string;
  pendingUser?: boolean;
  pendingThinking?: boolean;
  userText?: string;
}
