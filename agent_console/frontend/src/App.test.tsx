import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";

let setNebulaVisibility: ((visible: boolean) => void) | null = null;
let animationTime = 0;
let nextAnimationFrameId = 1;
let animationFrames = new Map<number, FrameRequestCallback>();

function flushAnimationFrames(count: number) {
  for (let index = 0; index < count; index += 1) {
    const next = animationFrames.entries().next().value as [number, FrameRequestCallback] | undefined;
    if (!next) return;
    animationFrames.delete(next[0]);
    animationTime += 17;
    next[1](animationTime);
  }
}

class IntersectionObserverMock implements IntersectionObserver {
  readonly root = null;
  readonly rootMargin = "0px";
  readonly thresholds = [0];

  constructor(private readonly callback: IntersectionObserverCallback) {
    setNebulaVisibility = (visible) => this.callback([{ isIntersecting: visible } as IntersectionObserverEntry], this);
  }

  observe() { setNebulaVisibility?.(true); }
  disconnect() {}
  unobserve() {}
  takeRecords() { return []; }
}

function jsonResponse(payload: unknown): Response {
  return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
}

describe("module boundaries", () => {
  const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>();

  beforeEach(() => {
    setNebulaVisibility = null;
    animationTime = performance.now();
    nextAnimationFrameId = 1;
    animationFrames = new Map();
    window.__CLIDECK_BASE__ = "";
    window.history.replaceState({}, "", "/");
    fetchMock.mockReset();
    fetchMock.mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/api/snapshot")) return jsonResponse({ hosts: [], counts: {}, last_refresh_ms: null });
      if (url.endsWith("/api/hosts")) return jsonResponse({ hosts: [] });
      if (url.endsWith("/api/settings")) return jsonResponse({ desktop_notifications_enabled: false });
      if (url.endsWith("/api/video-notes/status")) return jsonResponse({
        module: {
          available: true,
          ready: false,
          running: false,
          starting: false,
          backend_running: false,
          frontend_running: false,
          root: "C:\\Users\\bihao\\Desktop\\BiliNote",
          backend_url: "http://127.0.0.1:8483",
          frontend_url: "http://127.0.0.1:3015",
          backend_port: 8483,
          frontend_port: 3015,
          python_executable: "C:\\Users\\bihao\\anaconda3\\python.exe",
          history_count: 23,
          note_output_dir: "C:\\Users\\bihao\\Desktop\\BiliNote\\backend\\note_results",
          capabilities: ["multi_platform_video", "speech_transcription", "ai_markdown_notes", "mind_map"],
          reason: "视频笔记引擎尚未启动。",
          logs: { backend: "backend.log", frontend: "frontend.log" },
        },
      });
      if (url.endsWith("/api/research/projects")) return jsonResponse({ projects: [] });
      if (url.includes("/api/idea-scout/workspace")) return jsonResponse({
        available: true,
        root: "D:\\research-idea-scout",
        reason: "",
        libraries: [{ library_id: "memory-agents", display_name: "Agent Memory", description: "Reusable memory mechanisms", created_at: "2026-07-27", profile_name: "agent_memory", preset: "balanced", sources: ["openalex"], article_count: 1, keep_count: 1, diagnostics: {} }],
        library: { library_id: "memory-agents", display_name: "Agent Memory", description: "Reusable memory mechanisms", created_at: "2026-07-27", profile_name: "agent_memory", preset: "balanced", sources: ["openalex"], article_count: 1, keep_count: 1, diagnostics: {} },
        papers: [{ id: 1, title: "Memory Agents", abstract: "", authors: [], year: 2026, venue: "ICLR", url: "", priority: "keep", profile_name: "agent_memory", idea_core: "Persistent memory for agents", transferable_mechanism: "", fit_reason: "", risk_or_limitation: "", rank_score: 9.1, score_overall_fit: 8.8, score_theory_novelty: 8.4, scores: {}, fulltext_status: "", analysis_status: "not_requested", analysis_generated_at: "", analysis_components: {}, research_fields: {}, reports: {} }],
        jobs: [],
        search_options: {
          source_presets: [{ label: "快速默认", description: "Fast", sources: ["openalex", "arxiv"] }],
          source_items: [],
          preset_limits: { frugal: { raw_collect_limit: 80, prefilter_keep: 40, score_top_k: 20 } },
          codex_models: [{ value: "", label: "使用默认模型" }],
          default_codex_cmd: "codex exec",
          max_seed_file_mb: 12,
        },
        topic_map: {
          summary: "Memory research landscape",
          covered_article_count: 1,
          clusters: [{ id: "memory", label: "Agent memory", rationale: "Reusable memory", keywords: ["memory"], article_ids: [1], article_count: 1, keep_count: 1, avg_rank: 9.1, x: 50, y: 50, tone: 0, node_size: 100 }],
          paper_points: [{ id: 1, cluster_id: "memory", cluster_tone: 0, x: 50, y: 50, size: 9, title: "Memory Agents", year: 2026, venue: "ICLR", priority: "keep", rank_score: 9.1 }],
          paper_links: [],
          map_link_kind: "fallback",
          citation_edge_count: 0,
        },
        counts: { total: 1, keep: 1, shown: 1, matched: 1, average_rank: 9.1, top_rank: 9.1 },
      });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("IntersectionObserver", IntersectionObserverMock);
    vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
      const id = nextAnimationFrameId;
      nextAnimationFrameId += 1;
      animationFrames.set(id, callback);
      return id;
    });
    vi.stubGlobal("cancelAnimationFrame", (id: number) => { animationFrames.delete(id); });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("loads only fleet data in the default console", async () => {
    render(<App />);

    expect(await screen.findByRole("heading", { name: /运行中的工作，一眼看清/ })).toBeInTheDocument();
    const paths = fetchMock.mock.calls.map(([input]) => String(input));
    expect(paths).toEqual(expect.arrayContaining(["/api/snapshot", "/api/hosts", "/api/settings"]));
    expect(paths.some((path) => path.includes("/api/research/"))).toBe(false);
  });

  it("starts research requests only after entering the extension", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: /运行中的工作，一眼看清/ });

    await user.click(screen.getByRole("button", { name: /科研工作台/ }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith("/api/research/projects", expect.anything()));
    expect(await screen.findByRole("button", { name: "创建研究项目" })).toBeInTheDocument();
  });

  it("opens Idea Scout as a native extension without loading the research manager", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: /运行中的工作，一眼看清/ });

    await user.click(screen.getByRole("button", { name: /论文雷达/ }));

    expect(await screen.findByRole("heading", { name: "Agent Memory" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Memory Agents" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "主题星云图" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Agent memory/ })).toBeInTheDocument();
    const firstNebulaPaper = document.querySelector<SVGCircleElement>(".nebula-paper");
    const firstNebulaGroup = document.querySelector<SVGGElement>(".nebula-paper-group");
    expect(firstNebulaPaper).not.toBeNull();
    expect(firstNebulaGroup).not.toBeNull();
    expect(firstNebulaPaper?.getAttribute("cx")).toBe("0");
    expect(animationFrames.size).toBeGreaterThan(0);
    const initialTransform = firstNebulaGroup?.getAttribute("transform");
    animationTime = performance.now();
    act(() => flushAnimationFrames(12));
    expect(firstNebulaGroup?.getAttribute("transform")).not.toBe(initialTransform);
    expect(setNebulaVisibility).not.toBeNull();
    act(() => setNebulaVisibility?.(false));
    const pausedTransform = firstNebulaGroup?.getAttribute("transform");
    act(() => flushAnimationFrames(12));
    expect(firstNebulaGroup?.getAttribute("transform")).toBe(pausedTransform);
    await user.click(screen.getByRole("button", { name: /新建检索/ }));
    expect(screen.getByText("全文复核并重排")).toBeInTheDocument();
    expect(screen.getByText("CVF Open Access")).toBeInTheDocument();
    await user.click(screen.getByText("高级参数"));
    expect(screen.getByRole("spinbutton", { name: "原始采集上限" })).toBeInTheDocument();
    const paths = fetchMock.mock.calls.map(([input]) => String(input));
    expect(paths.some((path) => path.includes("/api/idea-scout/workspace"))).toBe(true);
    expect(paths.some((path) => path.includes("/api/research/"))).toBe(false);
  });

  it("opens BiliNote as a separate extension without touching its original workflow", async () => {
    const user = userEvent.setup();
    render(<App />);
    await screen.findByRole("heading", { name: /运行中的工作，一眼看清/ });

    await user.click(screen.getByRole("button", { name: /视频笔记/ }));

    expect(await screen.findByRole("heading", { name: "把视频讲解沉淀成可检索的研究笔记" })).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /启动 BiliNote/ })).toBeInTheDocument();
    expect(screen.getByText("23")).toBeInTheDocument();
    const paths = fetchMock.mock.calls.map(([input]) => String(input));
    expect(paths.some((path) => path.endsWith("/api/video-notes/status"))).toBe(true);
    expect(paths.some((path) => path.includes("/api/research/"))).toBe(false);
    expect(paths.some((path) => path.includes("/api/idea-scout/"))).toBe(false);
  });
});
