import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ToastProvider } from "../../context/ToastContext";
import { videoNotesGateway } from "../../lib/client";
import VideoNotesPage from "./VideoNotesPage";
import { StudyMarkdown } from "./StudyMarkdown";

vi.mock("./StudyMindMap", () => ({
  default: ({ markdown, title }: { markdown: string; title: string }) => <section aria-label={`${title}思维导图`}>{markdown}</section>,
}));

const moduleStatus = {
  available: true,
  ready: true,
  running: true,
  starting: false,
  backend_running: true,
  frontend_running: true,
  root: "C:/BiliNote",
  backend_url: "http://127.0.0.1:8483",
  frontend_url: "http://127.0.0.1:3015",
  backend_port: 8483,
  frontend_port: 3015,
  python_executable: "python",
  history_count: 1,
  note_output_dir: "C:/BiliNote/note_results",
  capabilities: [],
  reason: "",
  logs: { backend: "", frontend: "" },
};

const summary = {
  id: "math-note",
  title: "强化学习公式笔记",
  duration: 600,
  platform: "bilibili",
  video_id: "BV1MATH",
  source_url: "",
  cover_url: "",
  updated_at: 1,
  local_media_available: false,
  local_media_kind: "" as const,
  embed_url: "",
  description: "",
  transcript_language: "zh",
  version_count: 1,
};

const version = {
  id: "version-current",
  label: "版本 1",
  created_at: "2026-08-14T10:00:00+08:00",
  updated_at: 1,
  model_name: "gpt-5",
  style: "default",
  source: "bilinote",
  edited: false,
  revision_count: 0,
};

const versionFields = {
  selected_version_id: version.id,
  versions: [version],
};

const generationOptions = {
  platforms: [
    { value: "bilibili", label: "哔哩哔哩", hint: "视频课程" },
    { value: "local", label: "本地视频", hint: "本机文件" },
  ],
  qualities: [
    { value: "fast", label: "快速", hint: "优先速度" },
    { value: "medium", label: "平衡", hint: "速度与质量平衡" },
    { value: "slow", label: "高质量", hint: "优先质量" },
  ],
  styles: [
    { value: "minimal", label: "精简", hint: "保留重点" },
    { value: "academic", label: "学术", hint: "结构化研究笔记" },
  ],
  formats: [
    { value: "toc", label: "目录", hint: "章节目录" },
    { value: "link", label: "原片跳转", hint: "视频时间点" },
    { value: "screenshot", label: "原片截图", hint: "相关画面" },
    { value: "summary", label: "AI 总结", hint: "末尾总结" },
  ],
  models: [
    { provider_id: "provider-qwen", provider_name: "Qwen", model_name: "qwen3.5-flash" },
    { provider_id: "provider-openai", provider_name: "OpenAI", model_name: "gpt-5" },
  ],
  defaults: {
    platform: "bilibili",
    quality: "medium",
    style: "minimal",
    format: ["toc", "link", "summary"],
    video_understanding: false,
    video_interval: 4,
    grid_size: [3, 3] as [number, number],
  },
};

describe("VideoNotesPage markdown fidelity", () => {
  afterEach(() => vi.restoreAllMocks());

  it("renders BiliNote inline and display formulas instead of exposing dollar syntax", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({
      sessions: [summary],
      count: 1,
      module: moduleStatus,
    });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 基本定义\n\n内部状态 $s_t$。\n\n$$ \\pi^* = \\arg\\max_\\pi J(\\pi) $$",
        chapters: [{
          id: "chapter-1",
          title: "基本定义",
          start_seconds: 0,
          order: 0,
          content: "## 基本定义\n\n内部状态 $s_t$。\n\n$$ \\pi^* = \\arg\\max_\\pi J(\\pi) $$",
        }],
        transcript: [],
        messages: [],
        revisions: [],
        model_options: [],
        ...versionFields,
      },
    });

    const { container } = render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);

    await screen.findByText("强化学习公式笔记");
    await waitFor(() => expect(container.querySelector(".video-study-note-paper")).not.toBeNull());
    expect(container.querySelectorAll(".video-study-note-paper .katex").length).toBeGreaterThanOrEqual(2);
    expect(container.querySelector(".video-study-note-paper")).not.toHaveTextContent("$s_t$");
  });

  it("renders LaTeX bracket display math with text operators", () => {
    const markdown = String.raw`\[
\text{reduce-scatter} + \text{all-gather} \approx \text{all-reduce}
\]`;

    const { container } = render(<StudyMarkdown>{markdown}</StudyMarkdown>);

    expect(container.querySelector(".katex-display .katex")).not.toBeNull();
  });

  it("uses the same jump-pill treatment for internal directory links", () => {
    const markdown = "## 目录\n\n- [第一章](#第一章-content-0000)\n\n## 第一章 *Content-[00:00]\n\n正文";

    const { container } = render(<StudyMarkdown onSeek={vi.fn()}>{markdown}</StudyMarkdown>);

    const directoryLink = container.querySelector("a.study-markdown-internal-link");
    expect(directoryLink).toHaveTextContent("第一章");
    expect(decodeURIComponent(directoryLink?.getAttribute("href") || "")).toBe("#第一章-content-0000");
  });

  it("renders bare LaTeX commands embedded in generated prose", () => {
    const markdown = String.raw`因此在双对数坐标里，\log L 对 \log x 呈线性关系，斜率就是 -\alpha，截距是 \log A。

这也是为什么“log-log 图上接近直线”通常被解读为“原始尺度上满足幂律衰减”：所谓多项式衰减，指的就是 1/x^\alpha 这一类比指数衰减更慢的下降方式。`;

    const { container } = render(<StudyMarkdown>{markdown}</StudyMarkdown>);

    expect(container.querySelectorAll(".katex").length).toBeGreaterThanOrEqual(5);
    expect(container.querySelector(".katex-error")).toBeNull();
  });

  it("renders generated LaTeX code spans without converting ordinary code", () => {
    const markdown = "横轴是 `\\log x`，斜率是 `-\\alpha`，衰减项是 `1/x^\\alpha`；运行 `npm test` 验证。";

    const { container } = render(<StudyMarkdown>{markdown}</StudyMarkdown>);

    expect(container.querySelectorAll(".katex")).toHaveLength(3);
    expect(container.querySelector("code")).toHaveTextContent("npm test");
  });

  it("renders generated LaTeX code spans with subscripts", () => {
    const markdown = "GRPO 的组内标准差 `\\sigma_r`，分组标准差 `\\sigma_{group}`，普通代码 `reward_std`。";

    const { container } = render(<StudyMarkdown>{markdown}</StudyMarkdown>);

    expect(container.querySelectorAll(".katex")).toHaveLength(2);
    expect(container.querySelector("code")).toHaveTextContent("reward_std");
    expect(container.querySelector("code")).not.toHaveTextContent("sigma");
  });

  it("keeps chapters in one scrollable note and collapses side panes", async () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 第一章\n\n第一章内容\n\n## 第二章\n\n第二章内容",
        chapters: [
          { id: "chapter-1", title: "第一章", start_seconds: 0, order: 0, content: "## 第一章\n\n第一章内容" },
          { id: "chapter-2", title: "第二章", start_seconds: 60, order: 1, content: "## 第二章\n\n第二章内容" },
        ],
        transcript: [], messages: [], revisions: [], model_options: [], ...versionFields,
      },
    });

    const { container } = render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("第一章内容");
    expect(screen.getByText("第二章内容")).toBeInTheDocument();
    expect(container.querySelectorAll(".video-study-note-chapter")).toHaveLength(2);

    const callsBeforeJump = scrollIntoView.mock.calls.length;
    await userEvent.click(screen.getByRole("button", { name: /第二章/ }));
    expect(scrollIntoView.mock.calls.length).toBeGreaterThan(callsBeforeJump);

    await userEvent.click(container.querySelector(".video-study-timeline .video-study-collapse-trigger") as HTMLElement);
    expect(container.querySelector(".video-study-grid")).toHaveClass("video-video-collapsed");
    await userEvent.click(container.querySelector(".video-study-timeline .video-study-collapsed-rail") as HTMLElement);
    expect(container.querySelector(".video-study-grid")).not.toHaveClass("video-video-collapsed");
  });

  it("renders linked note directories with matching chapter anchors", async () => {
    const scrollIntoView = vi.fn();
    Element.prototype.scrollIntoView = scrollIntoView;
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 目录\n\n- [第一章](#第一章-content-0000)\n- [第一章](#第一章-content-0000-1)\n\n## 第一章 *Content-[00:00]\n\n正文一\n\n## 第一章 *Content-[00:00]\n\n正文二",
        chapters: [
          { id: "chapter-toc", title: "目录", start_seconds: 0, order: 0, content: "## 目录\n\n- [第一章](#第一章-content-0000)\n- [第一章](#第一章-content-0000-1)" },
          { id: "chapter-1", title: "第一章 *Content-[00:00]", start_seconds: 0, order: 1, content: "## 第一章 *Content-[00:00]\n\n正文一" },
          { id: "chapter-2", title: "第一章 *Content-[00:00]", start_seconds: 60, order: 2, content: "## 第一章 *Content-[00:00]\n\n正文二" },
        ],
        transcript: [], messages: [], revisions: [], model_options: [], ...versionFields,
      },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("正文二");

    const chapterHeadings = screen.getAllByRole("heading", { name: "第一章 *Content-[00:00]" });
    expect(chapterHeadings[0]).toHaveAttribute("id", "第一章-content-0000");
    expect(chapterHeadings[1]).toHaveAttribute("id", "第一章-content-0000-1");

    await userEvent.click(screen.getAllByRole("link", { name: "第一章" })[1]);
    expect(scrollIntoView).toHaveBeenCalledWith({ behavior: "auto", block: "start" });
    expect(scrollIntoView.mock.instances.at(-1)).toBe(chapterHeadings[1]);
    expect(screen.getByRole("slider", { name: "视频时间点" })).toHaveValue("60");
  });

  it("jumps to a typed video time in mm:ss, hh:mm:ss, or seconds", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 章节\n内容",
        chapters: [{ id: "chapter-1", title: "章节", start_seconds: 0, order: 0, content: "内容" }],
        transcript: [], messages: [], revisions: [], model_options: [], ...versionFields,
      },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("内容");

    const input = screen.getByRole("textbox", { name: "对话时间点" });
    const slider = screen.getByRole("slider", { name: "视频时间点" });
    await userEvent.clear(input);
    await userEvent.type(input, "01:30");
    await userEvent.click(screen.getByRole("button", { name: "定位" }));
    expect(slider).toHaveValue("90");
    expect(input.closest(".video-study-dialogue")).not.toBeNull();
    expect(input.closest(".video-study-timeline")).toBeNull();

    await userEvent.clear(input);
    await userEvent.type(input, "1:02:15");
    await userEvent.click(screen.getByRole("button", { name: "定位" }));
    expect(slider).toHaveValue("600");

    await userEvent.clear(input);
    await userEvent.type(input, "90");
    await userEvent.click(screen.getByRole("button", { name: "定位" }));
    expect(slider).toHaveValue("90");
  });

  it("uses the chapter start as a seek fallback for legacy screenshots without timestamps", () => {
    globalThis.ResizeObserver = class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as typeof ResizeObserver;
    const onSeek = vi.fn();
    const { container } = render(
      <StudyMarkdown fallbackSeconds={42} onSeek={onSeek}>
        {"![旧截图](/static/screenshots/screenshot_000_effb8432-legacy.jpg)"}
      </StudyMarkdown>,
    );

    const image = container.querySelector("img");
    expect(image).toHaveAttribute("data-video-seconds", "42");
    expect(image).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "跳转到视频时间 00:42" })).toBeInTheDocument();
    fireEvent.click(image as HTMLElement);
    expect(onSeek).toHaveBeenCalledWith(42);
  });

  it("can ask about a typed time without attaching the current video frame", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## Chapter\nContent",
        chapters: [{ id: "chapter-1", title: "Chapter", start_seconds: 0, order: 0, content: "Content" }],
        transcript: [], messages: [], revisions: [], model_options: generationOptions.models, ...versionFields,
      },
    });
    const chat = vi.spyOn(videoNotesGateway, "chat").mockResolvedValue({
      user_message: { id: "user-1", role: "user", content: "概念问题", at_seconds: 90, created_at: 1, version_id: version.id },
      assistant_message: { id: "assistant-1", role: "assistant", content: "回答", at_seconds: 90, created_at: 2, version_id: version.id },
      revision: null,
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("Content");
    const time = screen.getByRole("textbox", { name: "对话时间点" });
    await userEvent.clear(time);
    await userEvent.type(time, "01:30");
    await userEvent.click(screen.getByRole("checkbox", { name: "附加当前时间点截图" }));
    await userEvent.type(screen.getByRole("textbox", { name: "向视频学习助手提问" }), "概念问题");
    await userEvent.click(screen.getAllByRole("button", { name: "提问" })[0]);

    await waitFor(() => expect(chat).toHaveBeenCalledWith(summary.id, expect.objectContaining({
      at_seconds: 90,
      include_frame: false,
      question: "概念问题",
    }), expect.any(AbortSignal)));
  });

  it("can stop a stalled dialogue request and unlock the composer", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## Chapter\nContent",
        chapters: [{ id: "chapter-1", title: "Chapter", start_seconds: 0, order: 0, content: "Content" }],
        transcript: [], messages: [], revisions: [], model_options: generationOptions.models, ...versionFields,
      },
    });
    let requestSignal: AbortSignal | undefined;
    vi.spyOn(videoNotesGateway, "chat").mockImplementation((_sessionId, _payload, signal) => {
      requestSignal = signal;
      return new Promise((_resolve, reject) => signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("Content");
    const question = screen.getByRole("textbox", { name: "向视频学习助手提问" });
    await userEvent.type(question, "这个请求会卡住吗？");
    await userEvent.click(screen.getAllByRole("button", { name: "提问" })[0]);

    const stopButton = await screen.findByRole("button", { name: "停止请求" });
    expect(question).toBeDisabled();
    await userEvent.click(stopButton);

    await waitFor(() => expect(requestSignal?.aborted).toBe(true));
    await waitFor(() => expect(screen.queryByRole("button", { name: "停止请求" })).toBeNull());
    expect(question).toHaveValue("这个请求会卡住吗？");
    expect(screen.getAllByRole("button", { name: "提问" })[0]).toBeEnabled();
  });

  it("prefers a configured GPT model for learning dialogue", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 章节\n内容",
        chapters: [{ id: "chapter-1", title: "章节", start_seconds: 0, order: 0, content: "内容" }],
        transcript: [], messages: [], revisions: [], model_options: generationOptions.models, ...versionFields,
      },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);

    expect(await screen.findByLabelText("选择学习模型")).toHaveValue("provider-openai::gpt-5");
  });

  it("does not depend on a remote cover image for the initial local video frame", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    const localVideo = {
      ...summary,
      local_media_available: true,
      local_media_kind: "video" as const,
      cover_url: "https://i1.hdslb.com/bfs/archive/unavailable-in-workbench.jpg",
    };
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [localVideo], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...localVideo,
        markdown: "## 章节\n内容",
        chapters: [{ id: "chapter-1", title: "章节", start_seconds: 0, order: 0, content: "内容" }],
        transcript: [], messages: [], revisions: [], model_options: generationOptions.models, ...versionFields,
      },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);

    await waitFor(() => expect(document.querySelector("video")).not.toBeNull());
    const video = document.querySelector("video");
    expect(video).toHaveAttribute("preload", "auto");
    expect(video).not.toHaveAttribute("poster");
  });

  it("keeps tables, code blocks, images, and video time links available", async () => {
    globalThis.ResizeObserver = class ResizeObserver {
      observe() {}
      unobserve() {}
      disconnect() {}
    } as typeof ResizeObserver;
    const onSeek = vi.fn();
    const markdown = [
      "[原片 @ 02:30](https://www.bilibili.com/video/BV1MATH)",
      "",
      "| 方法 | 作用 |",
      "| --- | --- |",
      "| TD | 估计价值 |",
      "",
      "```python",
      "value = reward + gamma * next_value",
      "```",
      "",
      "![策略图](/api/screenshots/policy.png)",
      "![时间画面](/static/screenshots/screenshot_000_000150.jpg)",
    ].join("\n");

    render(<div className="markdown-body"><StudyMarkdown assetBaseUrl="http://127.0.0.1:8483" onSeek={onSeek}>{markdown}</StudyMarkdown></div>);

    await userEvent.click(screen.getByRole("button", { name: /原片 @ 02:30/ }));
    expect(onSeek).toHaveBeenCalledWith(150);
    expect(screen.getByRole("region", { name: "笔记表格" })).toContainElement(screen.getByRole("table"));
    expect(screen.getByText("PYTHON")).toBeInTheDocument();
    expect(document.querySelector(".study-markdown-code code")).toHaveTextContent("value = reward + gamma * next_value");
    expect(screen.getByRole("button", { name: "复制" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "策略图" })).toHaveAttribute("src", "http://127.0.0.1:8483/api/screenshots/policy.png");
    const timedImage = screen.getByRole("img", { name: "时间画面" });
    expect(timedImage).toHaveAttribute("data-video-seconds", "150");
    await userEvent.click(timedImage);
    expect(onSeek).toHaveBeenCalledWith(150);
    expect(screen.getByRole("button", { name: "跳转到视频时间 02:30" })).toBeInTheDocument();
  });

  it("copies and exports the full note and can hide or restore the transcript", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:video-note");
    const revokeObjectURL = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    let downloadedFilename = "";
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      downloadedFilename = this.download;
    });
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 完整笔记\n\n保留全部章节。",
        chapters: [{ id: "chapter-1", title: "完整笔记", start_seconds: 0, order: 0, content: "## 完整笔记\n\n保留全部章节。" }],
        transcript: [{ start: 0, end: 5, text: "原文第一段" }],
        messages: [],
        revisions: [],
        model_options: [],
        ...versionFields,
      },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);

    await screen.findByText("原文第一段");
    await userEvent.click(screen.getByRole("button", { name: "复制整篇笔记" }));
    expect(writeText).toHaveBeenCalledWith("## 完整笔记\n\n保留全部章节。");

    await userEvent.click(screen.getByRole("button", { name: "导出 Markdown" }));
    expect(downloadedFilename).toBe("强化学习公式笔记.md");
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:video-note");

    await userEvent.click(screen.getByRole("button", { name: "隐藏原文参照" }));
    expect(screen.queryByLabelText("视频转写")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "显示原文参照" }));
    expect(screen.getByLabelText("视频转写")).toBeInTheDocument();
  });

  it("removes a dismissed note suggestion from the dialogue immediately", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    const message = {
      id: "assistant-message-1",
      role: "assistant" as const,
      content: "杩欐槸涓€鏉″洖绛旂殑鍐呭",
      at_seconds: 42,
      created_at: 1,
      revision_id: "revision-1",
      version_id: version.id,
    };
    const revision = {
      id: "revision-1",
      action: "append" as const,
      chapter_id: "chapter-1",
      chapter_title: "绔犺妭",
      heading: "寤鸿鏂板",
      content: "寤鸿鍐呭",
      reason: "涓庡綋鍓嶈瘽棰樼浉鍏?",
      status: "proposed" as const,
      source_message_id: message.id,
      at_seconds: 42,
      created_at: 1,
      version_id: version.id,
    };
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 绔犺妭\n鍐呭",
        chapters: [{ id: "chapter-1", title: "绔犺妭", start_seconds: 0, order: 0, content: "鍐呭" }],
        transcript: [],
        messages: [message],
        revisions: [revision],
        model_options: [],
        ...versionFields,
      },
    });
    const dismiss = vi.spyOn(videoNotesGateway, "dismissRevision").mockResolvedValue({
      revision: { ...revision, status: "dismissed", dismissed_at: 2 },
    });

    const { container } = render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("杩欐槸涓€鏉″洖绛旂殑鍐呭");
    const revisionCard = container.querySelector(".video-study-revision");
    expect(revisionCard).not.toBeNull();

    await userEvent.click(revisionCard?.querySelector("button") as HTMLElement);

    await waitFor(() => expect(container.querySelector(".video-study-revision")).toBeNull());
    expect(dismiss).toHaveBeenCalledWith(summary.id, revision.id);
  });

  it("opens the full-note mind map and returns to chapter reading", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "# 完整笔记\n\n## 第一章\n章节一内容\n\n## 第二章\n整篇图谱必须包含第二章",
        chapters: [{ id: "chapter-1", title: "第一章", start_seconds: 0, order: 0, content: "## 第一章\n章节一内容" }],
        transcript: [],
        messages: [],
        revisions: [],
        model_options: [],
        ...versionFields,
      },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);

    await screen.findByText("章节一内容");
    expect(screen.queryByText("整篇图谱必须包含第二章")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "打开思维导图" }));
    expect(await screen.findByLabelText("强化学习公式笔记思维导图")).toHaveTextContent("整篇图谱必须包含第二章");
    await userEvent.click(screen.getByRole("button", { name: "返回笔记正文" }));
    expect(await screen.findByText("章节一内容")).toBeInTheDocument();
  });

  it("switches note text and dialogue context together by version", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    const versions = [
      { ...version, id: "version-new", label: "版本 2", created_at: "2026-08-14T10:00:00+08:00" },
      { ...version, id: "version-old", label: "版本 1", created_at: "2026-08-13T10:00:00+08:00", model_name: "gpt-4.1" },
    ];
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [{ ...summary, version_count: 2 }], count: 1, module: moduleStatus });
    const sessionSpy = vi.spyOn(videoNotesGateway, "session").mockImplementation(async (_sessionId, versionId = "") => {
      const old = versionId === "version-old";
      const markdown = old ? "## 旧版章节\n\n旧版独立内容" : "## 新版章节\n\n新版独立内容";
      return {
        session: {
          ...summary,
          version_count: 2,
          markdown,
          chapters: [{ id: old ? "chapter-old" : "chapter-new", title: old ? "旧版章节" : "新版章节", start_seconds: 0, order: 0, content: markdown }],
          transcript: [],
          messages: [],
          revisions: [],
          model_options: [],
          selected_version_id: old ? "version-old" : "version-new",
          versions,
        },
      };
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);

    await screen.findByText("新版独立内容");
    await userEvent.selectOptions(screen.getByLabelText("选择笔记版本"), "version-old");
    expect(await screen.findByText("旧版独立内容")).toBeInTheDocument();
    expect(screen.queryByText("新版独立内容")).not.toBeInTheDocument();
    expect(sessionSpy).toHaveBeenLastCalledWith("math-note", "version-old");
  });

  it("opens CliDeck's native generator instead of the BiliNote iframe", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 章节\n内容",
        chapters: [{ id: "chapter-1", title: "章节", start_seconds: 0, order: 0, content: "内容" }],
        transcript: [], messages: [], revisions: [], model_options: [], ...versionFields,
      },
    });
    vi.spyOn(videoNotesGateway, "generationOptions").mockResolvedValue({ options: generationOptions });

    const { container } = render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("强化学习公式笔记");
    await userEvent.click(screen.getByRole("button", { name: "生成新笔记" }));

    expect(await screen.findByText("把视频带进研习室")).toBeInTheDocument();
    expect(screen.getByText("素材入口")).toBeInTheDocument();
    expect(screen.getByText("蒸馏方式")).toBeInTheDocument();
    expect(container.querySelector(".video-generation-studio iframe")).toBeNull();
  });

  it("submits the native generation options through the CliDeck gateway", async () => {
    Element.prototype.scrollIntoView = vi.fn();
    vi.spyOn(videoNotesGateway, "library").mockResolvedValue({ sessions: [summary], count: 1, module: moduleStatus });
    vi.spyOn(videoNotesGateway, "session").mockResolvedValue({
      session: {
        ...summary,
        markdown: "## 章节\n内容",
        chapters: [{ id: "chapter-1", title: "章节", start_seconds: 0, order: 0, content: "内容" }],
        transcript: [], messages: [], revisions: [], model_options: [], ...versionFields,
      },
    });
    vi.spyOn(videoNotesGateway, "generationOptions").mockResolvedValue({ options: generationOptions });
    const createTask = vi.spyOn(videoNotesGateway, "createGenerationTask").mockResolvedValue({
      task: { task_id: "native-task", status: "PENDING", message: "" },
    });
    vi.spyOn(videoNotesGateway, "generationTask").mockResolvedValue({
      task: { task_id: "native-task", status: "PENDING", message: "" },
    });

    render(<ToastProvider><VideoNotesPage navigate={() => undefined} /></ToastProvider>);
    await screen.findByText("强化学习公式笔记");
    await userEvent.click(screen.getByRole("button", { name: "生成新笔记" }));
    await screen.findByText("OpenAI · gpt-5");
    await userEvent.type(screen.getByPlaceholderText("粘贴 B 站、YouTube、抖音或快手链接"), "【Stanford CS336 第九讲】 https://www.bilibili.com/video/BV1NATIVE?p=9&vd_source=example");
    await userEvent.click(screen.getByRole("button", { name: "开始生成" }));

    await waitFor(() => expect(createTask).toHaveBeenCalledWith(expect.objectContaining({
      video_url: "https://www.bilibili.com/video/BV1NATIVE?p=9&vd_source=example",
      platform: "bilibili",
      provider_id: "provider-openai",
      model_name: "gpt-5",
      format: ["toc", "link", "summary"],
    })));
  });
});
