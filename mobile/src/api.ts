import { isAllowedLanHttpHost } from "./pairing";
import type { ApprovalDecision, Profile, ScreenKeyAction, SendRoute, SnapshotResponse, TimelineResponse } from "./types";

type FetchLike = typeof fetch;

const REQUEST_TIMEOUT_MS = 10_000;
const defaultFetch: FetchLike = (input, init) => globalThis.fetch(input, init);

export class CliDeckApi {
  private readonly baseUrl: string;

  constructor(
    private readonly profile: Profile,
    private readonly fetcher: FetchLike = defaultFetch,
    private readonly requestTimeoutMs = REQUEST_TIMEOUT_MS,
  ) {
    if (!isAllowedLanHttpHost(profile.host)) {
      throw new Error("Only private LAN HTTP hosts are allowed");
    }
    this.baseUrl = `http://${profile.host}:${profile.port}/agent-console`;
  }

  ping(): Promise<unknown> {
    return this.get("/api/mobile/ping");
  }

  config(): Promise<unknown> {
    return this.get("/api/mobile/config");
  }

  snapshot(refresh = false): Promise<SnapshotResponse> {
    return this.get(`/api/snapshot${refresh ? "?refresh=1" : ""}`) as Promise<SnapshotResponse>;
  }

  timeline(key: string, limit = 120, before: number | null = null): Promise<TimelineResponse> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (before !== null) {
      params.set("before", String(before));
    }
    return this.get(`/api/sessions/${encodeURIComponent(key)}/timeline?${params.toString()}`) as Promise<TimelineResponse>;
  }

  sendText(key: string, route: SendRoute, text: string): Promise<unknown> {
    return this.post(`/api/sessions/${encodeURIComponent(key)}/${route}`, { text });
  }

  sendScreenKey(key: string, action: ScreenKeyAction): Promise<unknown> {
    return this.post(`/api/sessions/${encodeURIComponent(key)}/screen-key`, { action });
  }

  approvals(key: string): Promise<unknown> {
    return this.get(`/api/sessions/${encodeURIComponent(key)}/approvals`);
  }

  resolveApproval(key: string, approvalId: string, decision: ApprovalDecision): Promise<unknown> {
    return this.post(`/api/sessions/${encodeURIComponent(key)}/approvals/${encodeURIComponent(approvalId)}`, { decision });
  }

  private get(path: string): Promise<unknown> {
    return this.request(path, { headers: this.authHeaders() });
  }

  private post(path: string, payload: unknown): Promise<unknown> {
    return this.request(path, {
      method: "POST",
      headers: { ...this.authHeaders(), "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  }

  private async request(path: string, init: RequestInit): Promise<unknown> {
    const controller = typeof AbortController === "undefined" ? null : new AbortController();
    let timedOut = false;
    const timeout = controller
      ? setTimeout(() => {
          timedOut = true;
          controller.abort();
        }, this.requestTimeoutMs)
      : null;
    try {
      const response = await this.fetcher(`${this.baseUrl}${path}`, controller ? { ...init, signal: controller.signal } : init);
      const data = await readJson(response);
      if (!response.ok) {
        const message = typeof data.detail === "string" ? data.detail : `CliDeck request failed with ${response.status}`;
        throw new Error(message);
      }
      return data;
    } catch (error) {
      if (timedOut || isAbortError(error)) {
        throw new Error("CliDeck request timed out. Check that the desktop LAN service is running and reachable.");
      }
      throw error;
    } finally {
      if (timeout) {
        clearTimeout(timeout);
      }
    }
  }

  private authHeaders(): Record<string, string> {
    return {
      Accept: "application/json",
      Authorization: `Bearer ${this.profile.token}`,
    };
  }
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

async function readJson(response: Response): Promise<Record<string, unknown>> {
  const text = await response.text();
  if (!text) return {};
  try {
    const value = JSON.parse(text) as unknown;
    return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
  } catch {
    return {};
  }
}
