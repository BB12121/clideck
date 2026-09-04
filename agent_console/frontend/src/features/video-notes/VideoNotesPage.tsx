import {
  ArrowLeft,
  Bot,
  BookOpen,
  BrainCircuit,
  Captions,
  Check,
  ChevronRight,
  Clock3,
  Copy,
  Download,
  ExternalLink,
  FilePlus2,
  History,
  Library,
  Layers3,
  LoaderCircle,
  MessageCircle,
  NotebookPen,
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  Play,
  RefreshCw,
  Send,
  Settings2,
  Sparkles,
  Video,
  X,
} from "lucide-react";
import { FormEvent, KeyboardEvent, lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button, EmptyState, ErrorState, LoadingState } from "../../components/ui";
import { useToast } from "../../context/ToastContext";
import { videoNotesGateway } from "../../lib/client";
import type {
  NoteChapter,
  NoteRevisionProposal,
  NoteVersionSummary,
  VideoLearningLibrary,
  VideoLearningMessage,
  VideoLearningModelOption,
  VideoLearningSession,
  VideoNotesModuleStatus,
} from "../../lib/types";
import { markdownHeadingSlug, StudyMarkdown } from "./StudyMarkdown";
import { NativeNoteGenerator } from "./NativeNoteGenerator";
import { copyMarkdown, downloadMarkdown } from "./noteArtifacts";

const StudyMindMap = lazy(() => import("./StudyMindMap"));

interface VideoNotesPageProps {
  navigate: (path: string) => void;
}

type MobilePane = "timeline" | "notes" | "dialogue";
type NoteView = "note" | "mindmap";

// The BiliNote bridge currently waits up to 120 seconds for its backend.
// End the browser request slightly earlier so a stalled provider cannot leave
// the composer locked behind an endless "正在理解" state (and under the
// Cloudflare 120-second proxy limit).
const CHAT_REQUEST_TIMEOUT_MS = 110_000;

export default function VideoNotesPage({ navigate }: VideoNotesPageProps) {
  const { showToast } = useToast();
  const [library, setLibrary] = useState<VideoLearningLibrary | null>(null);
  const [module, setModule] = useState<VideoNotesModuleStatus | null>(null);
  const [session, setSession] = useState<VideoLearningSession | null>(null);
  const [selectedSessionId, setSelectedSessionId] = useState("");
  const [selectedChapterId, setSelectedChapterId] = useState("");
  const [atSeconds, setAtSeconds] = useState(0);
  const [timeInput, setTimeInput] = useState("00:00");
  const [question, setQuestion] = useState("");
  const [includeFrame, setIncludeFrame] = useState(true);
  const [selectedModel, setSelectedModel] = useState("");
  const [loading, setLoading] = useState(true);
  const [sessionLoading, setSessionLoading] = useState(false);
  const [switchingVersion, setSwitchingVersion] = useState(false);
  const [starting, setStarting] = useState(false);
  const [asking, setAsking] = useState(false);
  const [savingRevisionId, setSavingRevisionId] = useState("");
  const [error, setError] = useState("");
  const [generatorOpen, setGeneratorOpen] = useState(false);
  const [legacyOpen, setLegacyOpen] = useState(false);
  const [legacyPath, setLegacyPath] = useState("");
  const [showTranscript, setShowTranscript] = useState(true);
  const [noteView, setNoteView] = useState<NoteView>("note");
  const [mobilePane, setMobilePane] = useState<MobilePane>("timeline");
  const [videoCollapsed, setVideoCollapsed] = useState(false);
  const [dialogueCollapsed, setDialogueCollapsed] = useState(false);
  const [playerRevision, setPlayerRevision] = useState(0);
  const mediaRef = useRef<HTMLMediaElement | null>(null);
  const timeInputRef = useRef<HTMLInputElement | null>(null);
  const activeNotePositionRef = useRef("");
  const dialogueEndRef = useRef<HTMLDivElement | null>(null);
  const notePaperRef = useRef<HTMLDivElement | null>(null);
  const chapterRefs = useRef<Record<string, HTMLElement | null>>({});
  const chatAbortRef = useRef<AbortController | null>(null);
  const pendingQuestionRef = useRef("");
  const cancelRequestedRef = useRef(false);

  useEffect(() => () => {
    cancelRequestedRef.current = true;
    chatAbortRef.current?.abort();
  }, []);

  const appUrl = useMemo(() => {
    if (!module) return "";
    const hostname = window.location.hostname || "127.0.0.1";
    const host = hostname.includes(":") ? `[${hostname}]` : hostname;
    return `http://${host}:${module.frontend_port}/`;
  }, [module]);

  const legacySrc = useMemo(() => {
    if (!appUrl) return "";
    const path = legacyPath.replace(/^\/+/, "");
    return `${appUrl}${path}${path.includes("?") ? "&" : "?"}embed=clideck`;
  }, [appUrl, legacyPath]);

  const loadLibrary = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    try {
      const result = await videoNotesGateway.library();
      setLibrary(result);
      setModule(result.module);
      setSelectedSessionId((current) => current || result.sessions[0]?.id || "");
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (!quiet) setLoading(false);
    }
  }, []);

  const loadSession = useCallback(async (sessionId: string, quiet = false, versionId = "") => {
    if (!sessionId) {
      setSession(null);
      return;
    }
    if (!quiet) setSessionLoading(true);
    try {
      const result = await videoNotesGateway.session(sessionId, versionId);
      setSession(result.session);
      setAtSeconds(0);
      setTimeInput("00:00");
      activeNotePositionRef.current = "";
      setSelectedChapterId(result.session.chapters[0]?.id || "");
      setSelectedModel((current) => current || modelValue(preferredModel(result.session.model_options)));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      if (!quiet) setSessionLoading(false);
    }
  }, []);

  useEffect(() => { void loadLibrary(); }, [loadLibrary]);
  useEffect(() => { if (selectedSessionId) void loadSession(selectedSessionId); }, [loadSession, selectedSessionId]);
  useEffect(() => {
    if (!module?.starting && !starting) return;
    const timer = window.setInterval(() => void loadLibrary(true), 1_500);
    return () => window.clearInterval(timer);
  }, [loadLibrary, module?.starting, starting]);
  useEffect(() => {
    if (module?.ready || module?.backend_running) {
      setStarting(false);
      if (selectedSessionId) void loadSession(selectedSessionId, true);
    }
  }, [loadSession, module?.backend_running, module?.ready, selectedSessionId]);
  useEffect(() => { dialogueEndRef.current?.scrollIntoView({ block: "nearest" }); }, [session?.messages.length, asking]);
  useEffect(() => {
    const container = notePaperRef.current;
    if (!container || noteView !== "note" || !session?.chapters.length) return;

    const updateActiveChapter = () => {
      const containerTop = container.getBoundingClientRect().top;
      // Use a stable reading line instead of the viewport center. This keeps
      // the media position aligned with the content currently being read.
      const readingLine = Math.min(120, Math.max(72, container.clientHeight * 0.2));
      let nearest = session.chapters[0];
      let nearestTop = Number.NEGATIVE_INFINITY;
      session.chapters.forEach((chapter) => {
        const node = chapterRefs.current[chapter.id];
        if (!node) return;
        const top = node.getBoundingClientRect().top - containerTop;
        if (top <= readingLine && top > nearestTop) {
          nearest = chapter;
          nearestTop = top;
        }
      });
      let markerSeconds: number | null = null;
      let markerTop = Number.NEGATIVE_INFINITY;
      const imageMarkers = Array.from(container.querySelectorAll<HTMLElement>("[data-video-seconds]"));
      imageMarkers.forEach((node) => {
        const chapterNode = node.closest<HTMLElement>("[data-chapter-id]");
        if (chapterNode?.dataset.chapterId && chapterNode.dataset.chapterId !== nearest.id) return;
        const top = node.getBoundingClientRect().top - containerTop;
        if (top > readingLine || top < markerTop) return;
        const seconds = Number(node.dataset.videoSeconds);
        if (!Number.isFinite(seconds) || seconds < 0) return;
        markerTop = top;
        markerSeconds = seconds;
      });
      const nextSeconds = markerSeconds ?? nearest.start_seconds;
      const positionKey = `${nearest.id}:${nextSeconds}`;
      if (activeNotePositionRef.current === positionKey) return;
      activeNotePositionRef.current = positionKey;
      setSelectedChapterId(nearest.id);
      setAtSeconds(nextSeconds);
      setTimeInput(formatTime(nextSeconds));
      if (mediaRef.current && Math.abs(mediaRef.current.currentTime - nextSeconds) > 0.5) {
        mediaRef.current.currentTime = nextSeconds;
      }
    };

    updateActiveChapter();
    container.addEventListener("scroll", updateActiveChapter, { passive: true });
    return () => container.removeEventListener("scroll", updateActiveChapter);
  }, [noteView, session?.id, session?.chapters]);

  useEffect(() => {
    const container = notePaperRef.current;
    const outline = container?.previousElementSibling;
    if (!(outline instanceof HTMLElement) || !session?.chapters.length || noteView !== "note") return;
    const handleClick = (event: Event) => {
      const target = event.target;
      if (!(target instanceof HTMLElement)) return;
      const button = target.closest("button");
      if (!button) return;
      const index = Array.from(outline.querySelectorAll("button")).indexOf(button);
      const chapter = session.chapters[index];
      if (chapter) {
        setSelectedChapterId(chapter.id);
        chapterRefs.current[chapter.id]?.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    };
    outline.addEventListener("click", handleClick);
    return () => outline.removeEventListener("click", handleClick);
  }, [noteView, session?.id, session?.chapters]);

  const selectedChapter = useMemo(() => {
    if (!session) return null;
    return session.chapters.find((chapter) => chapter.id === selectedChapterId) || chapterAt(session.chapters, atSeconds);
  }, [atSeconds, selectedChapterId, session]);

  const pendingByMessage = useMemo(() => {
    // Dismissed proposals remain in storage for audit/history, but should not
    // reappear as resolved cards when the session is loaded again.
    const revisions = (session?.revisions || []).filter((revision) => revision.status !== "dismissed");
    return new Map(revisions.map((revision) => [revision.source_message_id, revision]));
  }, [session?.revisions]);

  const activeTranscriptIndex = useMemo(() => {
    if (!session?.transcript.length) return -1;
    const containing = session.transcript.findIndex((item) => item.start <= atSeconds && item.end >= atSeconds);
    if (containing >= 0) return containing;
    let nearest = 0;
    for (let index = 0; index < session.transcript.length; index += 1) {
      if (session.transcript[index].start <= atSeconds) nearest = index;
      else break;
    }
    return nearest;
  }, [atSeconds, session?.transcript]);

  async function startModule(openPath = "") {
    setStarting(true);
    setError("");
    try {
      const result = await videoNotesGateway.start();
      setModule(result.module);
      showToast(result.module.ready ? "BiliNote 已启动" : "BiliNote 正在启动", "success");
      setLegacyPath(openPath);
      setLegacyOpen(true);
      if (!result.module.ready) window.setTimeout(() => void loadLibrary(true), 1_000);
    } catch (reason) {
      const message = reason instanceof Error ? reason.message : String(reason);
      setError(message);
      showToast(message, "error");
      setStarting(false);
    }
  }

  function openCompatibility(path = "") {
    // Bundled mode intentionally has no second BiliNote frontend process.
    // Keep the old iframe fallback for an explicitly configured external
    // checkout, but route bundled users to the integrated settings page.
    if (module?.runtime_mode === "bundled") {
      navigate("/video-notes/settings");
      return;
    }
    setLegacyPath(path);
    if (module?.ready) setLegacyOpen(true);
    else void startModule(path);
  }

  const handleGenerated = useCallback(async (taskId: string) => {
    await loadLibrary(true);
    setSelectedSessionId(taskId);
    await loadSession(taskId);
    setGeneratorOpen(false);
    showToast("新笔记已进入视频研习室", "success");
  }, [loadLibrary, loadSession, showToast]);

  function moveTo(seconds: number, chapterId?: string) {
    if (!session) return;
    const next = Math.max(0, Math.min(Number(seconds) || 0, session.duration || Number.MAX_SAFE_INTEGER));
    setAtSeconds(next);
    setTimeInput(formatTime(next));
    const chapter = chapterId
      ? session.chapters.find((item) => item.id === chapterId)
      : chapterAt(session.chapters, next);
    if (chapter) {
      activeNotePositionRef.current = `${chapter.id}:${next}`;
      setSelectedChapterId(chapter.id);
    }
    if (mediaRef.current) {
      mediaRef.current.currentTime = next;
      void mediaRef.current.play().catch(() => undefined);
    } else {
      setPlayerRevision((value) => value + 1);
    }
  }

  function handleTimeChange(seconds: number) {
    setAtSeconds(seconds);
    if (timeInputRef.current !== document.activeElement) setTimeInput(formatTime(seconds));
  }

  function jumpToTypedTime() {
    const parsed = parseTimePosition(timeInput);
    if (parsed === null) {
      showToast("请输入正确的时间，例如 01:30、01:02:15 或 90", "error");
      return;
    }
    moveTo(parsed);
  }

  function jumpToChapter(chapter: NoteChapter) {
    setSelectedChapterId(chapter.id);
    chapterRefs.current[chapter.id]?.scrollIntoView({ behavior: "smooth", block: "start" });
    moveTo(chapter.start_seconds, chapter.id);
  }

  async function submitQuestion(event?: FormEvent) {
    event?.preventDefault();
    if (!session || !question.trim() || asking) return;
    if (!module?.backend_running) {
      showToast("先启动 BiliNote，学习助手才能调用已配置的模型。", "info");
      return;
    }
    const typedSeconds = parseTimePosition(timeInput);
    if (timeInput.trim() && typedSeconds === null) {
      showToast("请输入正确的时间，例如 01:30、1:02:15 或 90", "error");
      return;
    }
    const [providerId, modelName] = splitModelValue(selectedModel);
    const pendingQuestion = question.trim();
    const questionSeconds = Math.max(0, Math.min(typedSeconds ?? atSeconds, session.duration || Number.MAX_SAFE_INTEGER));
    if (Math.abs(questionSeconds - atSeconds) > 0.01) moveTo(questionSeconds);
    setQuestion("");
    setAsking(true);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), CHAT_REQUEST_TIMEOUT_MS);
    cancelRequestedRef.current = false;
    chatAbortRef.current = controller;
    pendingQuestionRef.current = pendingQuestion;
    try {
      const result = await videoNotesGateway.chat(session.id, {
        at_seconds: questionSeconds,
        question: pendingQuestion,
        include_frame: includeFrame,
        provider_id: providerId,
        model_name: modelName,
        version_id: session.selected_version_id,
      }, controller.signal);
      setSession((current) => current ? {
        ...current,
        messages: [...current.messages, result.user_message, result.assistant_message],
        revisions: result.revision ? [...current.revisions, result.revision] : current.revisions,
      } : current);
      if (result.revision) showToast("回答完成，并整理出一条笔记建议", "success");
    } catch (reason) {
      setQuestion(pendingQuestion);
      const message = controller.signal.aborted && !cancelRequestedRef.current
        ? "请求未在限定时间内完成，已停止本次提问；你可以检查模型服务后重试。"
        : reason instanceof Error ? reason.message : String(reason);
      if (!cancelRequestedRef.current) showToast(message, "error");
    } finally {
      window.clearTimeout(timeoutId);
      if (chatAbortRef.current === controller) chatAbortRef.current = null;
      pendingQuestionRef.current = "";
      setAsking(false);
    }
  }

  function cancelQuestion() {
    const pendingQuestion = pendingQuestionRef.current;
    cancelRequestedRef.current = true;
    chatAbortRef.current?.abort();
    if (pendingQuestion) setQuestion(pendingQuestion);
    showToast("已停止本次提问，可以修改后重试。", "info");
  }

  function handleQuestionKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submitQuestion();
    }
  }

  async function applyRevision(revision: NoteRevisionProposal) {
    if (!session) return;
    setSavingRevisionId(revision.id);
    try {
      const result = await videoNotesGateway.applyRevision(session.id, revision.id);
      setSession(result.session);
      setSelectedChapterId(revision.chapter_id);
      setMobilePane("notes");
      showToast(`已整理到“${revision.chapter_title}”`, "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSavingRevisionId("");
    }
  }

  async function switchVersion(versionId: string) {
    if (!session || versionId === session.selected_version_id || switchingVersion) return;
    setSwitchingVersion(true);
    try {
      const result = await videoNotesGateway.session(session.id, versionId);
      setSession(result.session);
      const nextChapter = chapterAt(result.session.chapters, atSeconds) || result.session.chapters[0];
      setSelectedChapterId(nextChapter?.id || "");
      showToast(`已切换到${result.session.versions.find((item) => item.id === versionId)?.label || "所选版本"}`, "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSwitchingVersion(false);
    }
  }

  async function dismissRevision(revision: NoteRevisionProposal) {
    if (!session) return;
    try {
      const result = await videoNotesGateway.dismissRevision(session.id, revision.id);
      setSession((current) => current ? {
        ...current,
        // A dismissed proposal is kept by the backend for history, but it is
        // no longer a pending card in the current dialogue. Removing both
        // ids also keeps the UI correct if the backend normalizes the id.
        revisions: current.revisions.filter((item) => item.id !== revision.id && item.id !== result.revision.id),
      } : current);
      showToast("已忽略这条笔记建议", "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }

  async function copyCurrentNote() {
    if (!session) return;
    try {
      await copyMarkdown(session.markdown);
      showToast("整篇笔记已复制", "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }

  function exportCurrentNote() {
    if (!session) return;
    try {
      const filename = downloadMarkdown(session.markdown, session.title);
      showToast(`已导出 ${filename}`, "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }

  const isEmpty = !loading && library?.sessions.length === 0;

  return (
    <div className="video-study-shell">
      <header className="video-study-appbar">
        <button className="research-exit" type="button" aria-label="返回控制台" onClick={() => navigate("/")}><ArrowLeft size={17} /><span>返回控制台</span></button>
        <div className="video-study-brand"><span><NotebookPen size={18} /></span><div><strong>视频研习室</strong><small>WATCH · ASK · DISTILL</small></div></div>
        <div className="video-study-app-actions">
          <span className={module?.backend_running ? "video-study-engine online" : "video-study-engine"}><i />{module?.backend_running ? "AI 引擎在线" : "AI 引擎未启动"}</span>
          <button type="button" aria-label="生成新笔记" title="生成新笔记" onClick={() => setGeneratorOpen(true)}><FilePlus2 size={15} /><span>生成新笔记</span></button>
          <button type="button" aria-label="视频笔记引擎设置" title="视频笔记引擎设置" onClick={() => navigate("/video-notes/settings")}><Settings2 size={15} /><span>设置</span></button>
          <button type="button" aria-label="刷新视频笔记" onClick={() => void loadLibrary()}><RefreshCw className={loading ? "spin" : ""} size={16} /></button>
        </div>
      </header>

      {loading ? <main className="video-study-loading"><LoadingState label="正在整理视频学习资料" /></main> : null}
      {!loading && error && !library ? <main className="video-study-loading"><ErrorState title="无法打开视频研习室" message={error} onRetry={() => void loadLibrary()} /></main> : null}

      {isEmpty ? (
        <main className="video-study-empty">
          <section>
            <div className="video-study-empty-mark"><Video size={38} /><span><Sparkles size={16} /></span></div>
            <span className="section-kicker">From lecture to knowledge</span>
            <h1>先生成一份视频笔记，<br />再从时间点开始深入理解</h1>
            <p>保留 BiliNote 的下载、转写、截图、思维导图和模型配置；生成完成后，笔记会自动进入这里，成为可提问、可持续补充的学习材料。</p>
            <div><Button variant="primary" disabled={!(module?.engine_available ?? module?.available)} onClick={() => setGeneratorOpen(true)}><Play size={15} />生成第一份笔记</Button>{module?.reason && !(module?.engine_available ?? module?.available) ? <small>{module.reason}</small> : null}</div>
          </section>
        </main>
      ) : null}

      {!loading && library?.sessions.length ? (
        <main className="video-study-workspace">
          <section className="video-study-sessionbar">
            <div className="video-study-session-cover">{session?.cover_url ? <img src={session.cover_url} alt="" /> : <Video size={22} />}</div>
            <div className="video-study-session-title"><span><Library size={12} />学习资料</span><strong>{session?.title || "正在读取视频笔记"}</strong></div>
            <label className="video-study-session-select"><History size={14} /><select aria-label="选择视频笔记" value={selectedSessionId} onChange={(event) => setSelectedSessionId(event.target.value)}>{library.sessions.map((item) => <option value={item.id} key={item.id}>{item.title}</option>)}</select><ChevronRight size={13} /></label>
            <div className="video-study-clock"><Clock3 size={13} /><strong>{formatTime(atSeconds)}</strong><span>/ {formatTime(session?.duration || 0)}</span></div>
          </section>

          {sessionLoading || !session ? <div className="video-study-stage-loading"><LoadingState label="正在铺开视频、转写与笔记" /></div> : (
            <div className={`video-study-grid ${videoCollapsed ? "video-video-collapsed" : ""} ${dialogueCollapsed ? "video-dialogue-collapsed" : ""}`}>
              <section className={`video-study-pane video-study-timeline ${videoCollapsed ? "pane-collapsed" : ""} ${showTranscript ? "" : "transcript-hidden"} ${mobilePane === "timeline" ? "mobile-active" : ""}`}>
                <button className="video-study-collapsed-rail" type="button" aria-label={videoCollapsed ? "展开视频与时间线" : "收起视频与时间线"} title={videoCollapsed ? "展开视频与时间线" : "收起视频与时间线"} onClick={() => setVideoCollapsed((value) => !value)}>{videoCollapsed ? <PanelLeftOpen size={15} /> : <PanelLeftClose size={15} />}<span>视频</span></button>
                <button className="video-study-collapse-trigger" type="button" aria-label="收起视频与时间线" title="收起视频与时间线" onClick={() => setVideoCollapsed(true)}><PanelLeftClose size={14} /></button>
                <header><div><span className="pane-index">01</span><div><strong>视频与时间线</strong><small>点击转写，定位学习上下文</small></div></div>{session.source_url ? <a href={session.source_url} target="_blank" rel="noreferrer" title="打开原视频"><ExternalLink size={14} /></a> : null}</header>
                <div className="video-study-player">
                  <MediaPlayer session={session} atSeconds={atSeconds} revision={playerRevision} mediaRef={mediaRef} onTimeChange={handleTimeChange} />
                  <div className="video-study-scrubber"><span>{formatTime(atSeconds)}</span><input aria-label="视频时间点" type="range" min={0} max={Math.max(1, Math.floor(session.duration || 1))} value={Math.min(atSeconds, session.duration || 0)} onChange={(event) => moveTo(Number(event.target.value))} /><span>{formatTime(session.duration)}</span></div>
                </div>
                {showTranscript ? <>
                  <div className="video-study-transcript-head"><span><Captions size={13} />转写时间线</span><small>{session.transcript_language || "auto"} · {session.transcript.length} 段</small></div>
                  <div className="video-study-transcript" aria-label="视频转写">
                    {session.transcript.map((item, index) => <button className={index === activeTranscriptIndex ? "active" : ""} type="button" key={`${item.start}-${index}`} onClick={() => moveTo(item.start)}><time>{formatTime(item.start)}</time><span>{item.text}</span></button>)}
                  </div>
                </> : <button className="video-study-transcript-collapsed" type="button" onClick={() => setShowTranscript(true)}><Captions size={18} /><strong>原文参照已收起</strong><span>点击重新展开转写时间线</span></button>}
              </section>

              <section className={`video-study-pane video-study-notes ${noteView === "mindmap" ? "mindmap-active" : ""} ${mobilePane === "notes" ? "mobile-active" : ""}`}>
                <header>
                  <div><span className="pane-index">02</span><div><strong>{noteView === "note" ? "生长中的笔记" : "整篇知识图谱"}</strong><small>{noteView === "note" ? "对话理解会整理到当前版本" : "用结构浏览当前版本，点击节点可展开或收起"}</small></div></div>
                  <div className="video-study-note-tools">
                    <VersionSelector session={session} busy={switchingVersion} onChange={switchVersion} />
                    <span className="video-study-saved"><Check size={12} />本地保存</span>
                    <button className={noteView === "mindmap" ? "active" : ""} type="button" aria-label={noteView === "note" ? "打开思维导图" : "返回笔记正文"} title={noteView === "note" ? "打开整篇思维导图" : "返回笔记正文"} onClick={() => setNoteView((value) => value === "note" ? "mindmap" : "note")}><BrainCircuit size={13} /><span>{noteView === "note" ? "图谱" : "笔记"}</span></button>
                    <button type="button" aria-label={showTranscript ? "隐藏原文参照" : "显示原文参照"} title={showTranscript ? "隐藏原文参照" : "显示原文参照"} onClick={() => setShowTranscript((value) => !value)}><Captions size={13} /><span>原文</span></button>
                    <button type="button" aria-label="复制整篇笔记" title="复制整篇笔记" onClick={() => void copyCurrentNote()}><Copy size={13} /><span>复制</span></button>
                    <button type="button" aria-label="导出 Markdown" title="导出 Markdown" onClick={exportCurrentNote}><Download size={13} /><span>导出</span></button>
                  </div>
                </header>
                {noteView === "note" ? <>
                  <nav className="video-study-outline" aria-label="笔记章节">{session.chapters.map((chapter) => <button className={chapter.id === selectedChapter?.id ? "active" : ""} type="button" key={chapter.id} onClick={() => { setSelectedChapterId(chapter.id); moveTo(chapter.start_seconds, chapter.id); }}><span>{String(chapter.order + 1).padStart(2, "0")}</span><strong>{chapter.title}</strong><time>{formatTime(chapter.start_seconds)}</time></button>)}</nav>
                  <article className="video-study-note-paper video-study-note-paper-stream" ref={notePaperRef}>
                    <div className="video-study-note-context"><span>连续阅读 · 滚动自动定位时间</span><button type="button" onClick={() => moveTo(atSeconds)}><Clock3 size={12} />{formatTime(atSeconds)}</button></div>
                    <div className="video-study-note-stream">
                      {session.chapters.length ? session.chapters.map((chapter, chapterIndex) => <article className={`video-study-note-chapter ${chapter.id === selectedChapter?.id ? "active" : ""}`} data-chapter-id={chapter.id} key={chapter.id} ref={(node) => { chapterRefs.current[chapter.id] = node; }}>
                        <div className="video-study-note-chapter-meta"><span>{String(chapter.order + 1).padStart(2, "0")}</span><time>{formatTime(chapter.start_seconds)}</time></div>
                        <div className="markdown-body"><StudyMarkdown assetBaseUrl={module?.backend_url} fallbackSeconds={chapter.start_seconds} headingId={chapterHeadingId(session.chapters, chapterIndex)} headingSeconds={chapter.start_seconds} onSeek={moveTo}>{chapter.content}</StudyMarkdown></div>
                      </article>) : <article className="video-study-note-chapter"><div className="markdown-body"><StudyMarkdown assetBaseUrl={module?.backend_url} fallbackSeconds={0} onSeek={moveTo}>{session.markdown}</StudyMarkdown></div></article>}
                    </div>
                  </article>
                </> : <div className="video-study-mindmap-slot"><Suspense fallback={<div className="video-study-mindmap-loading"><LoaderCircle className="spin" size={18} /><span>正在铺开整篇知识图谱…</span></div>}><StudyMindMap markdown={session.markdown} title={session.title} onNotify={showToast} /></Suspense></div>}
              </section>

              <section className={`video-study-pane video-study-dialogue ${dialogueCollapsed ? "pane-collapsed" : ""} ${mobilePane === "dialogue" ? "mobile-active" : ""}`}>
                <button className="video-study-collapsed-rail" type="button" aria-label={dialogueCollapsed ? "展开时间点对话" : "收起时间点对话"} title={dialogueCollapsed ? "展开时间点对话" : "收起时间点对话"} onClick={() => setDialogueCollapsed((value) => !value)}>{dialogueCollapsed ? <PanelRightOpen size={15} /> : <PanelRightClose size={15} />}<span>提问</span></button>
                <button className="video-study-collapse-trigger" type="button" aria-label="收起时间点对话" title="收起时间点对话" onClick={() => setDialogueCollapsed(true)}><PanelRightClose size={14} /></button>
                <header><div><span className="pane-index">03</span><div><strong>带着时间点提问</strong><small>回答与笔记分开，建议确认后写入</small></div></div><Bot size={16} /></header>
                <div className="video-study-modelbar">
                  <span><Sparkles size={12} />学习模型</span>
                  {session.model_options.length ? <select aria-label="选择学习模型" value={selectedModel} onChange={(event) => setSelectedModel(event.target.value)}>{session.model_options.map((item) => <option value={modelValue(item)} key={modelValue(item)}>{item.provider_name} · {item.model_name}</option>)}</select> : <button type="button" onClick={() => openCompatibility("settings/model/openai")}>去配置模型</button>}
                </div>
                <div className="video-study-messages">
                  {!session.messages.length ? <DialogueWelcome onPick={setQuestion} /> : null}
                  {session.messages.map((message) => <DialogueMessage key={message.id} sessionId={session.id} assetBaseUrl={module?.backend_url || ""} message={message} revision={pendingByMessage.get(message.id)} saving={savingRevisionId === pendingByMessage.get(message.id)?.id} onSeek={moveTo} onApply={applyRevision} onDismiss={dismissRevision} />)}
                  {asking ? <div className="video-study-thinking"><span><LoaderCircle className="spin" size={14} /></span><div><strong>正在理解这一段</strong><small>对照转写、章节笔记和前文对话</small></div></div> : null}
                  <div ref={dialogueEndRef} />
                </div>
                <form className="video-study-composer" onSubmit={submitQuestion}>
                  <div className="video-study-composer-head">
                    <div className="video-study-anchor"><span><Clock3 size={12} />{formatTime(atSeconds)}</span><small>{selectedChapter?.title || "当前片段"}</small></div>
                    <span className="video-study-composer-hint">提问上下文</span>
                  </div>
                  <div className="video-study-dialogue-controls">
                    <label className="video-study-time-control"><Clock3 size={12} /><span>跳到</span><input ref={timeInputRef} id="video-time-input" aria-label="对话时间点" inputMode="text" autoComplete="off" value={timeInput} placeholder="mm:ss / 秒" onChange={(event) => setTimeInput(event.target.value)} /><button type="button" onClick={jumpToTypedTime}>定位</button></label>
                    <label className="video-study-frame-toggle" title="将当前时间点截图附加到本次对话"><input type="checkbox" aria-label="附加当前时间点截图" checked={includeFrame} onChange={(event) => setIncludeFrame(event.target.checked)} /><span>带画面</span></label>
                  </div>
                  <textarea aria-label="向视频学习助手提问" value={question} disabled={asking} onChange={(event) => setQuestion(event.target.value)} onKeyDown={handleQuestionKeyDown} placeholder="例如：这里为什么要用重参数化？它解决了什么问题？" rows={3} />
                  <footer><span>Enter 发送 · Shift + Enter 换行</span>{asking ? <Button type="button" onClick={cancelQuestion}><X size={14} />停止请求</Button> : <Button variant="primary" type="submit" busy={asking} disabled={!question.trim() || !module?.backend_running}><Send size={14} />提问</Button>}</footer>
                </form>
              </section>
            </div>
          )}
        </main>
      ) : null}

      {library?.sessions.length ? <nav className="video-study-mobile-tabs" aria-label="视频研习视图"><button className={mobilePane === "timeline" ? "active" : ""} type="button" onClick={() => setMobilePane("timeline")}><Video size={16} />视频</button><button className={mobilePane === "notes" ? "active" : ""} type="button" onClick={() => setMobilePane("notes")}><BookOpen size={16} />笔记</button><button className={mobilePane === "dialogue" ? "active" : ""} type="button" onClick={() => setMobilePane("dialogue")}><MessageCircle size={16} />提问</button></nav> : null}

      <NativeNoteGenerator open={generatorOpen} module={module} onClose={() => setGeneratorOpen(false)} onModuleChange={setModule} onGenerated={handleGenerated} onOpenCompatibility={(path) => { setGeneratorOpen(false); openCompatibility(path); }} />

      {legacyOpen ? <div className="video-study-legacy-backdrop" role="dialog" aria-modal="true" aria-label="BiliNote 兼容工具箱"><section><header><div><Settings2 size={16} /><span><strong>BiliNote 兼容工具箱</strong><small>仅用于模型设置和暂未迁移的高级能力；生成笔记请使用工作台原生入口</small></span></div><div>{appUrl ? <a href={legacySrc || appUrl} target="_blank" rel="noreferrer"><ExternalLink size={14} />独立打开</a> : null}<button type="button" aria-label="关闭 BiliNote 兼容工具箱" onClick={() => { setLegacyOpen(false); void loadLibrary(true); }}><X size={18} /></button></div></header>{module?.ready ? <iframe src={legacySrc} title="BiliNote 兼容工具箱" allow="clipboard-read; clipboard-write" /> : <div className="video-study-legacy-start"><LoaderCircle className="spin" size={20} /><span>BiliNote 兼容工具箱正在启动…</span></div>}</section></div> : null}
    </div>
  );
}

function VersionSelector({ session, busy, onChange }: { session: VideoLearningSession; busy: boolean; onChange: (versionId: string) => void }) {
  const versions = session.versions || [];
  if (!versions.length) return null;
  const selectedIndex = versions.findIndex((item) => item.id === session.selected_version_id);
  const selected = versions[selectedIndex] || versions[0];
  const detail = [selected.label, versionDateLabel(selected), selected.model_name, selected.edited ? "含问答整理" : ""].filter(Boolean).join(" · ");
  return <label className="video-study-version" title={detail}>
    <span className="video-study-version-mark"><Layers3 size={12} /></span>
    <select aria-label="选择笔记版本" value={session.selected_version_id} disabled={busy || versions.length < 2} onChange={(event) => onChange(event.target.value)}>
      {versions.map((version) => <option value={version.id} key={version.id}>{versionOptionLabel(version)}</option>)}
    </select>
    <span className="video-study-version-count">{busy ? <LoaderCircle className="spin" size={10} /> : `${Math.max(1, versions.length - Math.max(0, selectedIndex))}/${versions.length}`}</span>
  </label>;
}

function versionOptionLabel(version: NoteVersionSummary): string {
  return [version.label, versionDateLabel(version), version.model_name, version.edited ? "已整理" : ""].filter(Boolean).join(" · ");
}

function versionDateLabel(version: NoteVersionSummary): string {
  if (!version.created_at) return "";
  const date = new Date(version.created_at);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }).format(date);
}

function MediaPlayer({ session, atSeconds, revision, mediaRef, onTimeChange }: { session: VideoLearningSession; atSeconds: number; revision: number; mediaRef: React.MutableRefObject<HTMLMediaElement | null>; onTimeChange: (seconds: number) => void }) {
  if (session.local_media_available && session.local_media_kind === "video") {
    return <video ref={(node) => { mediaRef.current = node; }} controls preload="auto" playsInline src={videoNotesGateway.mediaUrl(session.id)} onTimeUpdate={(event) => onTimeChange(event.currentTarget.currentTime)} />;
  }
  if (session.embed_url) {
    const src = `${session.embed_url}&t=${Math.floor(atSeconds)}`;
    return <iframe key={`${revision}-${Math.floor(atSeconds)}`} src={src} title={session.title} allow="autoplay; fullscreen; picture-in-picture" allowFullScreen />;
  }
  return <div className="video-study-audio-cover" style={session.cover_url ? { backgroundImage: `linear-gradient(rgba(8,20,29,.4), rgba(8,20,29,.8)), url(${session.cover_url})` } : undefined}><span><Captions size={19} /></span><strong>{session.title}</strong>{session.local_media_available ? <audio ref={(node) => { mediaRef.current = node; }} controls src={videoNotesGateway.mediaUrl(session.id)} onTimeUpdate={(event) => onTimeChange(event.currentTarget.currentTime)} /> : <small>此笔记没有本地媒体，仍可按转写时间点学习</small>}</div>;
}

function DialogueWelcome({ onPick }: { onPick: (question: string) => void }) {
  const prompts = ["这一段的核心结论是什么？", "为什么这里要这样设计？", "把这一段和前面的概念联系起来"];
  return <div className="video-study-welcome"><span><Bot size={19} /></span><h2>从不懂的那一秒开始问</h2><p>我会读取时间点附近的转写与当前笔记。回答之后，只把值得保留的新理解整理成笔记建议。</p><div>{prompts.map((prompt) => <button type="button" key={prompt} onClick={() => onPick(prompt)}>{prompt}<ChevronRight size={12} /></button>)}</div></div>;
}

function DialogueMessage({ sessionId, assetBaseUrl, message, revision, saving, onSeek, onApply, onDismiss }: { sessionId: string; assetBaseUrl: string; message: VideoLearningMessage; revision?: NoteRevisionProposal; saving: boolean; onSeek: (seconds: number) => void; onApply: (revision: NoteRevisionProposal) => void; onDismiss: (revision: NoteRevisionProposal) => void }) {
  return <article className={`video-study-message ${message.role}`}>
    <header><span>{message.role === "user" ? "我的问题" : "学习助手"}</span><button type="button" onClick={() => onSeek(message.at_seconds)}><Clock3 size={11} />{formatTime(message.at_seconds)}</button></header>
    {message.context ? <ContextPacket sessionId={sessionId} context={message.context} onSeek={onSeek} /> : null}
    <div className="markdown-body"><StudyMarkdown assetBaseUrl={assetBaseUrl} fallbackSeconds={message.at_seconds} onSeek={onSeek}>{message.content}</StudyMarkdown></div>
    {revision ? <RevisionCard assetBaseUrl={assetBaseUrl} onSeek={onSeek} revision={revision} saving={saving} onApply={onApply} onDismiss={onDismiss} /> : null}
  </article>;
}

function ContextPacket({ sessionId, context, onSeek }: { sessionId: string; context: NonNullable<VideoLearningMessage["context"]>; onSeek: (seconds: number) => void }) {
  const transcriptText = context.transcript.map((item) => item.text).join(" ");
  const noteReferences = context.notes?.length
    ? context.notes
    : context.chapter_title
      ? [{ id: context.chapter_id, title: context.chapter_title, start_seconds: context.start_seconds }]
      : [];
  return <aside className={`video-study-context-packet ${context.frame ? "" : "without-frame"}`}>
    {context.frame ? <button className="video-study-context-frame" type="button" onClick={() => onSeek(context.frame?.at_seconds || context.start_seconds)}><img src={videoNotesGateway.frameUrl(sessionId, context.frame.id)} alt={`${formatTime(context.frame.at_seconds)} 的视频画面`} /><span><Clock3 size={11} />{formatTime(context.frame.at_seconds)} · {context.frame.source === "exact_frame" ? "当前画面" : "附近笔记截图"}</span></button> : null}
    <div><header><span><Captions size={12} />语境包</span><time>{formatTime(context.start_seconds)}–{formatTime(context.end_seconds)}</time></header><p>{transcriptText || "当前时间点附近没有可用转写。"}</p>{noteReferences.length ? <div className="video-study-context-notes"><small><BookOpen size={10} />本次参考已有笔记</small><div>{noteReferences.map((note, index) => <button type="button" key={note.id || `${note.title}-${index}`} onClick={() => onSeek(note.start_seconds)}>{index === 0 ? "当前" : "相关"} · {note.title}</button>)}</div></div> : <small>当前没有可用的已有笔记。</small>}</div>
  </aside>;
}

function RevisionCard({ assetBaseUrl, onSeek, revision, saving, onApply, onDismiss }: { assetBaseUrl: string; onSeek: (seconds: number) => void; revision: NoteRevisionProposal; saving: boolean; onApply: (revision: NoteRevisionProposal) => void; onDismiss: (revision: NoteRevisionProposal) => void }) {
  if (revision.status !== "proposed") return <div className={`video-study-revision resolved ${revision.status}`}><span>{revision.status === "applied" ? <Check size={13} /> : <X size={13} />}{revision.status === "applied" ? `已整理到 ${revision.chapter_title}` : "已忽略这条建议"}</span></div>;
  return <aside className="video-study-revision"><header><span><NotebookPen size={13} />建议补充到</span><strong>{revision.chapter_title}</strong></header><h3>{revision.heading}</h3><div className="markdown-body"><StudyMarkdown assetBaseUrl={assetBaseUrl} fallbackSeconds={revision.at_seconds} onSeek={onSeek}>{revision.content}</StudyMarkdown></div><p>{revision.reason}</p><footer><button type="button" onClick={() => onDismiss(revision)}>暂不写入</button><Button variant="primary" busy={saving} onClick={() => onApply(revision)}><Check size={13} />整理进笔记</Button></footer></aside>;
}

function chapterAt(chapters: NoteChapter[], seconds: number): NoteChapter | null {
  if (!chapters.length) return null;
  let selected = chapters[0];
  chapters.forEach((chapter) => { if (chapter.start_seconds <= seconds) selected = chapter; });
  return selected;
}

function chapterHeadingId(chapters: NoteChapter[], chapterIndex: number): string {
  const baseSlug = markdownHeadingSlug(chapters[chapterIndex]?.title || "");
  const duplicateIndex = chapters
    .slice(0, chapterIndex)
    .filter((chapter) => markdownHeadingSlug(chapter.title) === baseSlug)
    .length;
  return duplicateIndex ? `${baseSlug}-${duplicateIndex}` : baseSlug;
}

function formatTime(value: number): string {
  const seconds = Math.max(0, Math.floor(Number(value) || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const remainder = seconds % 60;
  return hours ? `${hours.toString().padStart(2, "0")}:${minutes.toString().padStart(2, "0")}:${remainder.toString().padStart(2, "0")}` : `${minutes.toString().padStart(2, "0")}:${remainder.toString().padStart(2, "0")}`;
}

function parseTimePosition(value: string): number | null {
  const normalized = value.trim();
  if (!normalized) return null;

  if (/^\d+(?:\.\d+)?$/.test(normalized)) {
    const seconds = Number(normalized);
    return Number.isFinite(seconds) && seconds >= 0 ? seconds : null;
  }

  const parts = normalized.split(":");
  if (parts.length < 2 || parts.length > 3 || parts.some((part) => !/^\d+(?:\.\d+)?$/.test(part))) {
    return null;
  }

  const values = parts.map(Number);
  if (values.some((part) => !Number.isFinite(part) || part < 0)) return null;

  if (values.length === 2) {
    const [minutes, seconds] = values;
    if (seconds >= 60) return null;
    return minutes * 60 + seconds;
  }

  const [hours, minutes, seconds] = values;
  if (minutes >= 60 || seconds >= 60) return null;
  return hours * 3600 + minutes * 60 + seconds;
}

function modelValue(option?: { provider_id: string; model_name: string }): string {
  return option ? `${option.provider_id}::${option.model_name}` : "";
}

function preferredModel(options: VideoLearningModelOption[]): VideoLearningModelOption | undefined {
  return options.find((option) => option.provider_name.toLowerCase().includes("openai") || option.model_name.toLowerCase().startsWith("gpt")) || options[0];
}

function splitModelValue(value: string): [string, string] {
  const index = value.indexOf("::");
  return index < 0 ? ["", ""] : [value.slice(0, index), value.slice(index + 2)];
}
