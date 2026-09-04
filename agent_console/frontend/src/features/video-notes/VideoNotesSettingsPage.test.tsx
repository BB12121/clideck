import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../context/ToastContext";
import { videoNotesGateway } from "../../lib/client";
import VideoNotesSettingsPage from "./VideoNotesSettingsPage";

vi.mock("../../lib/client", () => ({
  videoNotesGateway: {
    settings: vi.fn(),
    updateRuntime: vi.fn(),
    saveProvider: vi.fn(),
    testProvider: vi.fn(),
    deleteProvider: vi.fn(),
    createModel: vi.fn(),
    deleteModel: vi.fn(),
    saveCookie: vi.fn(),
    startEngine: vi.fn(),
  },
}));

const settings = {
  providers: [{ id: "openai", name: "OpenAI", base_url: "https://api.openai.com/v1", api_key_configured: true, api_key_preview: "sk-****" }],
  models: [{ id: 1, provider_id: "openai", model_name: "gpt-5" }],
  cookies: {},
  runtime: { mode: "bundled", code_root: "/repo/vendor", data_root: "/data", note_output_dir: "/data/note_results", backend_port: 8483, restart_required: false },
  health: { ok: true },
};

describe("VideoNotesSettingsPage", () => {
  it("renders provider, model, cookie, runtime and health sections", async () => {
    vi.mocked(videoNotesGateway.settings).mockResolvedValue({ settings });
    render(<ToastProvider><VideoNotesSettingsPage navigate={vi.fn()} /></ToastProvider>);
    expect(await screen.findByRole("heading", { name: "视频笔记引擎设置" })).toBeInTheDocument();
    expect(screen.getByText("模型供应商")).toBeInTheDocument();
    expect(screen.getByText("下载 Cookie")).toBeInTheDocument();
    expect(screen.getByText("运行目录")).toBeInTheDocument();
  });

  it("never renders a provider api key returned by a mock response", async () => {
    vi.mocked(videoNotesGateway.settings).mockResolvedValue({ settings: { ...settings, providers: [{ ...settings.providers[0], api_key_preview: "sk-secret" }] } });
    render(<ToastProvider><VideoNotesSettingsPage navigate={vi.fn()} /></ToastProvider>);
    expect((await screen.findAllByText("OpenAI")).length).toBeGreaterThan(0);
    expect(screen.queryByText("sk-secret")).not.toBeInTheDocument();
  });
});
