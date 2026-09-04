import {
  ArrowRight,
  Check,
  Circle,
  Clock3,
  Cpu,
  FileVideo,
  Gauge,
  Image,
  Layers3,
  Link2,
  LoaderCircle,
  RefreshCw,
  Settings2,
  Sparkles,
  UploadCloud,
  WandSparkles,
  X,
} from "lucide-react";
import { ClipboardEvent, FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "../../components/ui";
import { videoNotesGateway } from "../../lib/client";
import type {
  VideoGenerationOptions,
  VideoGenerationPayload,
  VideoGenerationStatus,
  VideoGenerationTask,
  VideoLearningModelOption,
  VideoNotesModuleStatus,
} from "../../lib/types";

interface NativeNoteGeneratorProps {
  open: boolean;
  module: VideoNotesModuleStatus | null;
  onClose: () => void;
  onModuleChange: (module: VideoNotesModuleStatus) => void;
  onGenerated: (taskId: string) => Promise<void> | void;
  onOpenCompatibility: (path?: string) => void;
}

const phases: Array<{ status: VideoGenerationStatus; label: string; detail: string }> = [
  { status: "PARSING", label: "识别素材", detail: "确认平台、视频与元数据" },
  { status: "DOWNLOADING", label: "取得内容", detail: "下载音频、字幕和所需画面" },
  { status: "TRANSCRIBING", label: "整理原文", detail: "获取字幕或执行语音转写" },
  { status: "SUMMARIZING", label: "蒸馏知识", detail: "由所选 GPT 模型生成结构化笔记" },
  { status: "SAVING", label: "归档入库", detail: "保存笔记、时间线和学习上下文" },
];

const statusLabels: Record<VideoGenerationStatus, string> = {
  PENDING: "等待引擎接收",
  PARSING: "正在识别素材",
  DOWNLOADING: "正在取得视频内容",
  TRANSCRIBING: "正在整理视频原文",
  SUMMARIZING: "正在蒸馏知识",
  FORMATTING: "正在编排笔记",
  SAVING: "正在归档到研习室",
  SUCCESS: "笔记已进入研习室",
  FAILED: "本次生成没有完成",
};

const emptyPayload: VideoGenerationPayload = {
  video_url: "",
  platform: "bilibili",
  quality: "medium",
  model_name: "",
  provider_id: "",
  format: ["toc", "link", "summary"],
  style: "minimal",
  extras: "",
  video_understanding: false,
  video_interval: 4,
  grid_size: [3, 3],
};

export function NativeNoteGenerator({
  open,
  module,
  onClose,
  onModuleChange,
  onGenerated,
  onOpenCompatibility,
}: NativeNoteGeneratorProps) {
  const [options, setOptions] = useState<VideoGenerationOptions | null>(null);
  const [payload, setPayload] = useState<VideoGenerationPayload>(emptyPayload);
  const [localFile, setLocalFile] = useState<File | null>(null);
  const [task, setTask] = useState<VideoGenerationTask | null>(null);
  const [lastPayload, setLastPayload] = useState<VideoGenerationPayload | null>(null);
  const [loadingOptions, setLoadingOptions] = useState(false);
  const [startingEngine, setStartingEngine] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const completedTaskRef = useRef("");

  const engineAvailable = module?.engine_available ?? module?.available ?? false;
  const engineRunning = module?.backend_running ?? module?.engine_ready ?? false;

  async function loadOptions() {
    setLoadingOptions(true);
    try {
      const result = await videoNotesGateway.generationOptions();
      setOptions(result.options);
      setPayload((current) => {
        const firstModel = preferredModel(result.options.models);
        return {
          ...current,
          platform: current.platform || result.options.defaults.platform,
          quality: current.quality || result.options.defaults.quality,
          style: current.style || result.options.defaults.style,
          model_name: current.model_name || firstModel?.model_name || "",
          provider_id: current.provider_id || firstModel?.provider_id || "",
        };
      });
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoadingOptions(false);
    }
  }

  async function startEngine() {
    if (!engineAvailable || startingEngine) return;
    setStartingEngine(true);
    setError("");
    try {
      const started = await videoNotesGateway.startEngine();
      onModuleChange(started.module);
      if (started.module.backend_running) {
        await loadOptions();
        return;
      }
      for (let attempt = 0; attempt < 30; attempt += 1) {
        await delay(1_000);
        const report = await videoNotesGateway.status();
        onModuleChange(report.module);
        if (report.module.backend_running) {
          await loadOptions();
          return;
        }
      }
      throw new Error("BiliNote 引擎启动时间过长，请查看兼容工具箱中的后端日志。");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setStartingEngine(false);
    }
  }

  useEffect(() => {
    if (open && engineRunning) void loadOptions();
  }, [open, engineRunning]);

  useEffect(() => {
    if (!task?.task_id || task.status === "SUCCESS" || task.status === "FAILED") return;
    let cancelled = false;
    let timer = 0;
    const poll = async () => {
      try {
        const result = await videoNotesGateway.generationTask(task.task_id);
        if (cancelled) return;
        setTask(result.task);
        if (result.task.status === "SUCCESS" && completedTaskRef.current !== result.task.task_id) {
          completedTaskRef.current = result.task.task_id;
          await onGenerated(result.task.task_id);
          return;
        }
      } catch (reason) {
        if (!cancelled) setError(reason instanceof Error ? reason.message : String(reason));
      }
      if (!cancelled) timer = window.setTimeout(poll, 1_500);
    };
    timer = window.setTimeout(poll, 900);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [onGenerated, task?.status, task?.task_id]);

  const selectedModel = useMemo(
    () => options?.models.find((item) => item.provider_id === payload.provider_id && item.model_name === payload.model_name),
    [options?.models, payload.model_name, payload.provider_id],
  );

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting || isActiveTask(task)) return;
    if (!engineRunning) {
      await startEngine();
      return;
    }
    if (!payload.model_name || !payload.provider_id) {
      setError("请先选择一个已经配置好的 GPT 模型。");
      return;
    }
    const normalizedInput = payload.platform === "local" ? payload.video_url.trim() : extractWebUrl(payload.video_url);
    if (payload.platform !== "local" && !looksLikeWebUrl(normalizedInput)) {
      setError("请输入完整的视频链接，例如 https://…");
      return;
    }
    if (payload.platform === "local" && !localFile && !payload.video_url.trim()) {
      setError("请选择本地视频，或填写 BiliNote 后端能够访问的本机路径。");
      return;
    }
    setSubmitting(true);
    setError("");
    try {
      let videoUrl = normalizedInput;
      if (payload.platform === "local" && localFile) {
        const uploaded = await videoNotesGateway.uploadVideo(localFile);
        videoUrl = uploaded.upload.url;
      }
      const requestPayload = { ...payload, video_url: videoUrl };
      const result = await videoNotesGateway.createGenerationTask(requestPayload);
      completedTaskRef.current = "";
      setLastPayload(requestPayload);
      setTask(result.task);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setSubmitting(false);
    }
  }

  async function retry() {
    if (!task?.task_id || !lastPayload || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      const result = await videoNotesGateway.retryGenerationTask(task.task_id, lastPayload);
      completedTaskRef.current = "";
      setTask(result.task);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setSubmitting(false);
    }
  }

  function chooseModel(value: string) {
    const model = options?.models.find((item) => modelValue(item) === value);
    if (!model) return;
    setPayload((current) => ({ ...current, provider_id: model.provider_id, model_name: model.model_name }));
  }

  function chooseSource(value: string) {
    setPayload((current) => {
      const detected = detectPlatform(value);
      return { ...current, video_url: value, platform: detected || current.platform };
    });
  }

  function handleSourcePaste(event: ClipboardEvent<HTMLInputElement>) {
    const clipboard = event.clipboardData;
    const pasted = typeof clipboard?.getData === "function" ? clipboard.getData("text") : "";
    if (!pasted) return;
    const extracted = extractWebUrl(pasted);
    if (extracted === pasted.trim()) return;
    event.preventDefault();
    setPayload((current) => ({
      ...current,
      video_url: extracted,
      platform: detectPlatform(extracted) || current.platform,
    }));
  }

  function toggleFormat(value: string) {
    setPayload((current) => ({
      ...current,
      format: current.format.includes(value)
        ? current.format.filter((item) => item !== value)
        : [...current.format, value],
    }));
  }

  function resetDraft() {
    const firstModel = preferredModel(options?.models || []);
    setPayload({
      ...emptyPayload,
      model_name: firstModel?.model_name || "",
      provider_id: firstModel?.provider_id || "",
    });
    setLocalFile(null);
    setTask(null);
    setLastPayload(null);
    setError("");
    completedTaskRef.current = "";
  }

  if (!open) return null;

  return (
    <div className="video-generation-backdrop" role="dialog" aria-modal="true" aria-label="生成视频笔记">
      <section className="video-generation-studio">
        <header className="video-generation-header">
          <div className="video-generation-title">
            <span><WandSparkles size={18} /></span>
            <div><small>INGESTION DESK · 01</small><strong>把视频带进研习室</strong><p>选择素材与蒸馏方式，后续下载、转写和生成都在工作台内完成。</p></div>
          </div>
          <div className="video-generation-header-actions">
            <span className={engineRunning ? "online" : ""}><i />{engineRunning ? "引擎在线" : "引擎未启动"}</span>
            <button type="button" onClick={() => onOpenCompatibility()}><Settings2 size={14} />兼容工具箱</button>
            <button type="button" aria-label="关闭生成工作台" onClick={onClose}><X size={18} /></button>
          </div>
        </header>

        {!engineRunning ? (
          <div className="video-generation-engine-gate">
            <span><Cpu size={32} /></span>
            <small>LOCAL KNOWLEDGE ENGINE</small>
            <h2>先唤醒本地笔记引擎</h2>
            <p>CliDeck 会在后台启动 BiliNote 的下载、转写与生成能力，不会打开它原来的前端窗口。</p>
            <Button variant="primary" busy={startingEngine} disabled={!engineAvailable} onClick={() => void startEngine()}><Sparkles size={15} />启动生成引擎</Button>
            {!engineAvailable ? <em>{module?.reason || "未找到本机 BiliNote 后端。"}</em> : null}
            {error ? <div className="video-generation-error" role="alert">{error}</div> : null}
          </div>
        ) : (
          <form className="video-generation-body" onSubmit={submit}>
            <div className="video-generation-scroll">
              <section className="video-generation-section source">
                <header><span>01</span><div><strong>素材入口</strong><small>SOURCE</small></div><Link2 size={15} /></header>
                <div className="video-generation-platforms" role="group" aria-label="视频平台">
                  {(options?.platforms || []).map((item) => <button className={payload.platform === item.value ? "active" : ""} type="button" key={item.value} onClick={() => setPayload((current) => ({ ...current, platform: item.value }))}><strong>{item.label}</strong><small>{item.hint}</small></button>)}
                </div>
                {payload.platform === "local" ? (
                  <div className="video-generation-local-source">
                    <label className={localFile ? "has-file" : ""}>
                      <input type="file" accept="video/*,audio/*" onChange={(event) => setLocalFile(event.target.files?.[0] || null)} />
                      <span>{localFile ? <FileVideo size={22} /> : <UploadCloud size={22} />}</span>
                      <strong>{localFile?.name || "选择本地视频"}</strong>
                      <small>{localFile ? formatBytes(localFile.size) : "文件只会传到本机 BiliNote，不经过在线存储"}</small>
                    </label>
                    <div><span>或</span></div>
                    <label><span>本机路径</span><input value={payload.video_url} onChange={(event) => chooseSource(event.target.value)} placeholder="D:\\courses\\lecture.mp4" /></label>
                  </div>
                ) : (
                  <label className="video-generation-url"><span>视频链接</span><div><Link2 size={15} /><input autoFocus value={payload.video_url} onChange={(event) => chooseSource(event.target.value)} onPaste={handleSourcePaste} placeholder="粘贴 B 站、YouTube、抖音或快手链接" /></div><small>识别到平台后会自动切换，也支持从标题中自动提取链接。</small></label>
                )}
                <div className="video-generation-quality">
                  <span><Gauge size={14} />素材质量</span>
                  <div>{(options?.qualities || []).map((item) => <button className={payload.quality === item.value ? "active" : ""} type="button" key={item.value} title={item.hint} onClick={() => setPayload((current) => ({ ...current, quality: item.value }))}>{item.label}</button>)}</div>
                </div>
              </section>

              <section className="video-generation-section distill">
                <header><span>02</span><div><strong>蒸馏方式</strong><small>DISTILL</small></div><Sparkles size={15} /></header>
                <div className="video-generation-pair">
                  <label><span>GPT 模型</span>{options?.models.length ? <select value={selectedModel ? modelValue(selectedModel) : ""} onChange={(event) => chooseModel(event.target.value)}>{options.models.map((item) => <option key={modelValue(item)} value={modelValue(item)}>{item.provider_name} · {item.model_name}</option>)}</select> : <button className="video-generation-config-model" type="button" onClick={() => onOpenCompatibility("settings/model/openai")}><Settings2 size={14} />配置 GPT 模型</button>}<small>使用 BiliNote 中已经启用的模型配置。</small></label>
                  <label><span>笔记风格</span><select value={payload.style} onChange={(event) => setPayload((current) => ({ ...current, style: event.target.value }))}>{(options?.styles || []).map((item) => <option value={item.value} key={item.value}>{item.label}</option>)}</select><small>{options?.styles.find((item) => item.value === payload.style)?.hint}</small></label>
                </div>
                <div className="video-generation-formats">
                  <span>笔记包含</span>
                  <div>{(options?.formats || []).map((item) => {
                    const disabled = item.value === "screenshot" && !payload.video_understanding;
                    return <label className={`${payload.format.includes(item.value) ? "active" : ""} ${disabled ? "disabled" : ""}`} key={item.value} title={disabled ? "先启用视频理解" : item.hint}><input type="checkbox" checked={payload.format.includes(item.value)} disabled={disabled} onChange={() => toggleFormat(item.value)} />{item.value === "screenshot" ? <Image size={14} /> : item.value === "link" ? <Clock3 size={14} /> : <Layers3 size={14} />}<span><strong>{item.label}</strong><small>{item.hint}</small></span></label>;
                  })}</div>
                </div>
                <label className="video-generation-extras"><span>给笔记的额外要求 <small>可选</small></span><textarea rows={3} value={payload.extras} onChange={(event) => setPayload((current) => ({ ...current, extras: event.target.value }))} placeholder="例如：重点解释公式推导；保留所有实验结论；为关键概念补充直观类比……" /></label>
              </section>

              <section className="video-generation-section vision">
                <header><span>03</span><div><strong>视频理解</strong><small>VISION</small></div><Image size={15} /></header>
                <label className="video-generation-vision-toggle"><span><strong>把画面也交给多模态模型</strong><small>按间隔取帧并拼图，适合代码演示、公式板书和界面操作。</small></span><input type="checkbox" checked={payload.video_understanding} onChange={(event) => setPayload((current) => ({ ...current, video_understanding: event.target.checked, format: event.target.checked ? current.format : current.format.filter((item) => item !== "screenshot") }))} /></label>
                <div className="video-generation-vision-grid">
                  <label><span>采样间隔</span><div><input disabled={!payload.video_understanding} type="number" min={1} max={30} value={payload.video_interval} onChange={(event) => setPayload((current) => ({ ...current, video_interval: Number(event.target.value) }))} /><small>秒</small></div></label>
                  <label><span>拼图尺寸</span><div><input disabled={!payload.video_understanding} aria-label="拼图列数" type="number" min={1} max={10} value={payload.grid_size[0]} onChange={(event) => setPayload((current) => ({ ...current, grid_size: [Number(event.target.value), current.grid_size[1]] }))} /><small>×</small><input disabled={!payload.video_understanding} aria-label="拼图行数" type="number" min={1} max={10} value={payload.grid_size[1]} onChange={(event) => setPayload((current) => ({ ...current, grid_size: [current.grid_size[0], Number(event.target.value)] }))} /></div></label>
                </div>
              </section>
            </div>

            <aside className="video-generation-rail">
              <header><small>PIPELINE</small><strong>{task ? statusLabels[task.status] : "准备一条知识生产线"}</strong><p>{task?.message || "提交后可以留在这里看进度；关闭面板也不会中断后台任务。"}</p><ProgressMeter status={task?.status || null} /></header>
              <ol>{phases.map((phase, index) => <ProgressPhase key={phase.status} phase={phase} index={index} status={task?.status || null} />)}</ol>
              {task?.status === "FAILED" ? <div className="video-generation-failure"><strong>生成中断</strong><p>{task.message || error || "请检查视频地址、模型配置或 BiliNote 后端日志。"}</p><Button type="button" busy={submitting} onClick={() => void retry()}><RefreshCw size={14} />沿用设置重试</Button></div> : null}
              {error && task?.status !== "FAILED" ? <div className="video-generation-error" role="alert">{error}</div> : null}
              <footer>
                <button type="button" onClick={resetDraft}>清空重来</button>
                <Button variant="primary" type="submit" busy={submitting || loadingOptions} disabled={!options?.models.length || isActiveTask(task)}>{isActiveTask(task) ? <><LoaderCircle className="spin" size={14} />正在生成</> : <><span>开始生成</span><ArrowRight size={15} /></>}</Button>
              </footer>
            </aside>
          </form>
        )}
      </section>
    </div>
  );
}

function ProgressPhase({ phase, index, status }: { phase: typeof phases[number]; index: number; status: VideoGenerationStatus | null }) {
  const currentIndex = phaseIndex(status);
  const active = status === phase.status || (status === "FORMATTING" && phase.status === "SUMMARIZING");
  const complete = status === "SUCCESS" || currentIndex > index;
  return <li className={`${active ? "active" : ""} ${complete ? "complete" : ""}`}><span>{complete ? <Check size={13} /> : active ? <LoaderCircle className="spin" size={13} /> : <Circle size={10} />}</span><div><strong>{phase.label}</strong><small>{phase.detail}</small></div></li>;
}

function ProgressMeter({ status }: { status: VideoGenerationStatus | null }) {
  const progress = taskProgress(status);
  const failed = status === "FAILED";
  const active = Boolean(status && status !== "SUCCESS" && status !== "FAILED");
  const phase = status && status !== "PENDING" && status !== "SUCCESS" && status !== "FAILED"
    ? Math.min(phases.length, phaseIndex(status) + 1)
    : status === "SUCCESS" ? phases.length : 0;
  return <div className={`video-generation-progress ${active ? "is-active" : ""} ${failed ? "is-failed" : ""}`}>
    <div className="video-generation-progress-meta"><span>流程完成度</span><strong>{failed ? "中断" : status ? `${progress}%` : "待开始"}</strong></div>
    <div className="video-generation-progress-track" role="progressbar" aria-label="笔记生成流程完成度" aria-valuemin={0} aria-valuemax={100} aria-valuenow={progress}>
      <span style={{ width: `${progress}%` }} />
    </div>
    <small>{phase ? `第 ${phase} / ${phases.length} 步 · 当前步骤完成后会继续推进` : "提交后会按阶段更新"}</small>
  </div>;
}

function taskProgress(status: VideoGenerationStatus | null): number {
  if (!status) return 0;
  return {
    PENDING: 0,
    PARSING: 8,
    DOWNLOADING: 30,
    TRANSCRIBING: 55,
    SUMMARIZING: 78,
    FORMATTING: 88,
    SAVING: 95,
    SUCCESS: 100,
    FAILED: 0,
  }[status];
}

function phaseIndex(status: VideoGenerationStatus | null): number {
  if (!status || status === "PENDING") return -1;
  if (status === "FORMATTING") return 3;
  if (status === "SUCCESS") return phases.length;
  return phases.findIndex((phase) => phase.status === status);
}

function isActiveTask(task: VideoGenerationTask | null): boolean {
  return Boolean(task && task.status !== "SUCCESS" && task.status !== "FAILED");
}

function modelValue(model: VideoLearningModelOption): string {
  return `${model.provider_id}\u0000${model.model_name}`;
}

function preferredModel(models: VideoLearningModelOption[]): VideoLearningModelOption | undefined {
  return models.find((model) => model.provider_name.toLowerCase().includes("openai") || model.model_name.toLowerCase().startsWith("gpt")) || models[0];
}

function detectPlatform(value: string): string {
  const source = value.toLowerCase();
  if (source.includes("bilibili.com") || source.includes("b23.tv")) return "bilibili";
  if (source.includes("youtube.com") || source.includes("youtu.be")) return "youtube";
  if (source.includes("douyin.com")) return "douyin";
  if (source.includes("kuaishou.com") || source.includes("v.kuaishou.com")) return "kuaishou";
  return "";
}

function extractWebUrl(value: string): string {
  const trimmed = value.trim();
  if (!trimmed) return "";

  const match = trimmed.match(/https?:\/\/[^\s<>"'`]+/i);
  if (!match) return trimmed;

  const candidate = match[0].replace(/[，。！？；：、）】》”’.,!?;:)\]}>'"]+$/u, "");
  try {
    const parsed = new URL(candidate);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") return candidate;
  } catch {
    // Keep the extracted fragment while the user is still typing an URL.
  }
  return candidate || match[0];
}

function looksLikeWebUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:";
  } catch {
    return false;
  }
}

function formatBytes(value: number): string {
  if (value < 1024 * 1024) return `${Math.max(1, Math.round(value / 1024))} KB`;
  return `${(value / 1024 / 1024).toFixed(value > 100 * 1024 * 1024 ? 0 : 1)} MB`;
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}
