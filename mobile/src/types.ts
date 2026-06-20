export type ProfileDraft = {
  name?: string;
  host: string;
  port: number;
  token: string;
};

export type Profile = ProfileDraft & {
  id: string;
  name: string;
  createdAt: number;
  lastUsedAt: number;
};

export type HostSession = {
  key: string;
  host_id: string;
  platform: string;
  source: string;
  status: string;
  confidence: string;
  session_id?: string | null;
  cwd?: string | null;
  project_name?: string | null;
  last_event?: string | null;
  last_prompt?: string | null;
  last_response?: string | null;
  tmux_pane?: string | null;
  screen_session?: string | null;
  transcript_mtime_ms?: number | null;
};

export type HostSnapshot = {
  host_id: string;
  host_label: string;
  collected_at_ms: number;
  enable_actions?: boolean;
  sessions: HostSession[];
  errors: Array<{ host_id: string; message: string; kind: string }>;
};

export type SnapshotResponse = {
  hosts: HostSnapshot[];
  counts: Record<string, number>;
  last_refresh_ms: number | null;
};

export type TimelineResponse = {
  session: HostSession;
  host: { id: string; label: string };
  timeline: unknown[];
  error: string | null;
  next_before: number | null;
  has_more: boolean;
  terminal_capture: string | null;
  terminal_error: string | null;
};

export type SendRoute = "local-codex-prompt" | "local-input" | "screen-input";
export type ScreenKeyAction = "enter" | "escape" | "up" | "down" | "ctrl_c" | "accept" | "acceptForSession" | "decline" | "cancel";
export type ApprovalDecision = "accept" | "acceptForSession" | "decline" | "cancel";
