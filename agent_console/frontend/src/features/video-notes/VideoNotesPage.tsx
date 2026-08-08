import {
  ArrowLeft,
  Captions,
  Check,
  Clapperboard,
  ExternalLink,
  FileText,
  Film,
  History,
  LoaderCircle,
  Network,
  Play,
  RefreshCw,
  Settings2,
  Sparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Button, ErrorState } from "../../components/ui";
import { useToast } from "../../context/ToastContext";
import { videoNotesGateway } from "../../lib/client";
import type { VideoNotesModuleStatus } from "../../lib/types";

interface VideoNotesPageProps {
  navigate: (path: string) => void;
}

const capabilityLabels: Record<string, string> = {
  multi_platform_video: "多平台视频",
  local_video: "本地文件",
  speech_transcription: "语音转写",
  ai_markdown_notes: "AI 笔记",
  screenshots: "智能截图",
  source_timestamps: "原片跳转",
  mind_map: "思维导图",
  history: "历史版本",
  model_settings: "模型配置",
};

export default function VideoNotesPage({ navigate }: VideoNotesPageProps) {
  const { showToast } = useToast();
  const [module, setModule] = useState<VideoNotesModuleStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [starting, setStarting] = useState(false);
  const [frameLoaded, setFrameLoaded] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const result = await videoNotesGateway.status();
      setModule(result.module);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (!quiet) setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!module?.starting && !starting) return;
    const timer = window.setInterval(() => void load(true), 1_500);
    return () => window.clearInterval(timer);
  }, [load, module?.starting, starting]);
  useEffect(() => {
    if (module?.ready) setStarting(false);
  }, [module?.ready]);

  const appUrl = useMemo(() => {
    if (!module) return "";
    const hostname = window.location.hostname || "127.0.0.1";
    const formattedHost = hostname.includes(":") ? `[${hostname}]` : hostname;
    return `http://${formattedHost}:${module.frontend_port}/`;
  }, [module]);
  const embeddedAppUrl = appUrl ? `${appUrl}?embed=clideck` : "";

  async function startModule() {
    setStarting(true);
    setError("");
    try {
      const result = await videoNotesGateway.start();
      setModule(result.module);
      showToast(result.module.ready ? "视频笔记已启动" : "视频笔记正在启动", "success");
      if (!result.module.ready) window.setTimeout(() => void load(true), 1_000);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      setError(message);
      showToast(message, "error");
      setStarting(false);
    }
  }

  return (
    <div className={module?.ready ? "video-notes-shell ready" : "video-notes-shell"}>
      <header className="video-notes-appbar">
        <button className="research-exit" type="button" onClick={() => navigate("/")}><ArrowLeft size={17} /><span>返回控制台</span></button>
        <div className="video-notes-brand"><span><Clapperboard size={18} /></span><div><strong>视频笔记</strong><small>BiliNote · lecture to knowledge</small></div></div>
        <div className="video-notes-app-actions">
          {module?.ready ? <span className="video-notes-runtime-status"><i />{module.history_count} 份笔记</span> : null}
          {module?.ready ? <a href={appUrl} target="_blank" rel="noreferrer"><ExternalLink size={14} /><span>独立打开</span></a> : null}
          <button type="button" onClick={() => navigate("/idea-scout")}><FileText size={15} /><span>论文雷达</span></button>
          <button type="button" onClick={() => navigate("/research")}><Sparkles size={15} /><span>科研工作台</span></button>
          <button type="button" aria-label="刷新视频笔记状态" onClick={() => void load()}><RefreshCw className={loading ? "spin" : ""} size={16} /></button>
        </div>
      </header>

      <main className={module?.ready ? "video-notes-main ready" : "video-notes-main"}>
        {!module?.ready ? <section className="video-notes-brief" aria-labelledby="video-notes-title">
          <div className="video-notes-copy">
            <span className="section-kicker"><Film size={13} />Research media desk</span>
            <h1 id="video-notes-title">把视频讲解沉淀成可检索的研究笔记</h1>
            <p>保留 BiliNote 的完整工作流：下载或读取视频、语音转写、模型总结、智能截图、原片跳转、思维导图和历史版本。</p>
          </div>
          <div className="video-notes-facts" aria-label="视频笔记模块状态">
            <div><History size={17} /><span><strong>{module?.history_count ?? "—"}</strong><small>历史笔记</small></span></div>
            <div><Network size={17} /><span><strong>5+</strong><small>视频来源</small></span></div>
            <div><Captions size={17} /><span><strong>{module?.ready ? "READY" : module?.starting || starting ? "STARTING" : "LOCAL"}</strong><small>转写引擎</small></span></div>
          </div>
        </section> : null}

        {error && !module ? <ErrorState title="无法读取视频笔记模块" message={error} onRetry={() => void load()} /> : null}

        {module && !module.ready ? (
          <section className="video-notes-launch" aria-label="启动视频笔记">
            <div className="video-notes-launch-visual" aria-hidden="true">
              <span className="film-perforation" />
              <Clapperboard size={42} />
              <span className="film-play"><Play size={19} fill="currentColor" /></span>
            </div>
            <div className="video-notes-launch-copy">
              <span className="section-kicker">Local runtime</span>
              <h2>{module.starting || starting ? "正在启动视频笔记引擎" : "视频笔记引擎尚未运行"}</h2>
              <p>{module.reason || "启动后会在工作台内显示完整 BiliNote 界面。"}</p>
              <div className="video-notes-runtime-grid">
                <div className={module.backend_running ? "ready" : ""}><span>{module.backend_running ? <Check size={14} /> : <LoaderCircle size={14} />}</span><strong>笔记与转写后端</strong><small>端口 {module.backend_port}</small></div>
                <div className={module.frontend_running ? "ready" : ""}><span>{module.frontend_running ? <Check size={14} /> : <LoaderCircle size={14} />}</span><strong>BiliNote 完整界面</strong><small>端口 {module.frontend_port}</small></div>
              </div>
              <code title={module.root}>{module.root}</code>
              <div className="video-notes-launch-actions">
                <Button variant="primary" busy={starting || module.starting} disabled={!module.available} onClick={() => void startModule()}><Play size={15} />启动 BiliNote</Button>
                <Button variant="ghost" onClick={() => void load()}><RefreshCw size={15} />重新检测</Button>
              </div>
              {error ? <p className="video-notes-inline-error">{error}</p> : null}
            </div>
          </section>
        ) : null}

        {module?.ready ? (
          <section className="video-notes-stage" aria-label="BiliNote 视频笔记工作区">
            <header>
              <div className="video-notes-stage-title"><span className="live-dot" /><div><strong>BiliNote 工作区</strong><small>{module.history_count} 份历史笔记 · 后端与界面已连接</small></div></div>
              <div className="video-notes-capabilities">{module.capabilities.slice(0, 5).map((capability) => <span key={capability}>{capabilityLabels[capability] || capability}</span>)}</div>
              <a href={appUrl} target="_blank" rel="noreferrer"><ExternalLink size={14} />独立打开</a>
            </header>
            <div className="video-notes-frame-wrap">
              {!frameLoaded ? <div className="video-notes-frame-loading"><LoaderCircle className="spin" size={21} /><span>正在装入 BiliNote 完整界面</span></div> : null}
              <iframe
                className={frameLoaded ? "loaded" : ""}
                src={embeddedAppUrl}
                title="BiliNote 视频笔记"
                allow="clipboard-read; clipboard-write"
                onLoad={() => setFrameLoaded(true)}
              />
            </div>
            <footer><span><Settings2 size={13} />模型、下载器和转写设置仍由 BiliNote 管理</span><code title={module.note_output_dir}>{module.note_output_dir}</code></footer>
          </section>
        ) : null}
      </main>
    </div>
  );
}
