import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Archive,
  ArrowLeft,
  ArrowUpRight,
  Bot,
  BookOpen,
  Braces,
  Check,
  ChevronDown,
  CircleDot,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileSearch,
  FileText,
  FlaskConical,
  GitBranch,
  LibraryBig,
  Link2,
  LockKeyhole,
  LoaderCircle,
  KeyRound,
  Paperclip,
  Plus,
  Radar,
  RefreshCw,
  Search,
  Settings2,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { Button, EmptyState, ErrorState, LoadingState } from "../../components/ui";
import { useToast } from "../../context/ToastContext";
import { appBasePath, ideaScoutGateway } from "../../lib/client";
import { cn } from "../../lib/format";
import { dragNebulaParticle, stepNebulaSimulation, type NebulaParticle } from "./nebulaPhysics";
import { nebulaNodeTransform, shouldPaintNebulaFrame } from "./nebulaRendering";
import type {
  IdeaScoutJob,
  IdeaScoutPaper,
  IdeaScoutPaperDetail,
  IdeaScoutTopicMap,
  IdeaScoutWorkspace,
  IdeaScoutZoteroLocalPdfReport,
} from "../../lib/types";

const SOURCE_OPTIONS = [
  ["openalex", "OpenAlex"],
  ["arxiv", "arXiv"],
  ["openreview", "OpenReview"],
  ["cvf", "CVF Open Access"],
  ["acl", "ACL Anthology"],
  ["dblp", "DBLP"],
  ["crossref", "Crossref"],
  ["semanticscholar", "Semantic Scholar"],
] as const;

const ACTIVE_JOB_STATUSES = new Set(["queued", "running"]);
const ADVANCED_DEFAULTS = {
  raw_collect_limit: "",
  prefilter_keep: "",
  score_top_k: "",
  ai_concurrency: "8",
  translation_concurrency: "8",
  fulltext_rerank_top_k: "15",
  fulltext_rerank_concurrency: "8",
  fulltext_rerank_timeout: "900",
  fulltext_rerank_max_retries: "2",
  fulltext_top_k: "8",
  fulltext_concurrency: "8",
  fulltext_timeout: "900",
  fulltext_max_retries: "2",
};

type AdvancedOptions = typeof ADVANCED_DEFAULTS;
type AdvancedKey = keyof AdvancedOptions;

export default function IdeaScoutPage({
  libraryId,
  navigate,
}: {
  libraryId?: string;
  navigate: (path: string, options?: { replace?: boolean }) => void;
}) {
  const { showToast } = useToast();
  const [workspace, setWorkspace] = useState<IdeaScoutWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [draftQuery, setDraftQuery] = useState("");
  const [query, setQuery] = useState("");
  const [priority, setPriority] = useState("");
  const [sort, setSort] = useState("rank_score");
  const [paperLimit, setPaperLimit] = useState(100);
  const [topic, setTopic] = useState("");
  const [launchOpen, setLaunchOpen] = useState(false);
  const [description, setDescription] = useState("");
  const [seedFile, setSeedFile] = useState<File | null>(null);
  const [seedEnhance, setSeedEnhance] = useState(false);
  const [preset, setPreset] = useState("frugal");
  const [sources, setSources] = useState<string[]>(["openalex", "arxiv"]);
  const [profileLlm, setProfileLlm] = useState(true);
  const [dynamicAnchors, setDynamicAnchors] = useState(true);
  const [score, setScore] = useState(true);
  const [translate, setTranslate] = useState(true);
  const [citationExpansion, setCitationExpansion] = useState(false);
  const [fulltextRerank, setFulltextRerank] = useState(false);
  const [fulltextAnalysis, setFulltextAnalysis] = useState(false);
  const [codexCmd, setCodexCmd] = useState("");
  const [codexModel, setCodexModel] = useState("");
  const [advanced, setAdvanced] = useState<AdvancedOptions>(ADVANCED_DEFAULTS);
  const [starting, setStarting] = useState(false);
  const [expandedPaper, setExpandedPaper] = useState<number | null>(null);
  const [paperDetails, setPaperDetails] = useState<Record<number, IdeaScoutPaperDetail>>({});
  const [loadingPaper, setLoadingPaper] = useState<number | null>(null);
  const [operation, setOperation] = useState("");
  const initializedSearchOptions = useRef(false);

  const load = useCallback(async (quiet = false) => {
    if (quiet) setRefreshing(true);
    else setLoading(true);
    try {
      const next = await ideaScoutGateway.workspace({ libraryId, query, priority, sort, topic, limit: paperLimit });
      setWorkspace(next);
      setError("");
      if (!libraryId && next.library) navigate(`/idea-scout/${encodeURIComponent(next.library.library_id)}`, { replace: true });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [libraryId, navigate, paperLimit, priority, query, sort, topic]);

  useEffect(() => { void load(false); }, [load]);

  useEffect(() => {
    if (!workspace?.search_options || initializedSearchOptions.current) return;
    initializedSearchOptions.current = true;
    setCodexCmd(workspace.search_options.default_codex_cmd || "codex exec");
  }, [workspace?.search_options]);

  useEffect(() => {
    if (expandedPaper == null) return;
    const timer = window.setTimeout(() => {
      document.querySelector(`[data-paper-id="${expandedPaper}"]`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 120);
    return () => window.clearTimeout(timer);
  }, [expandedPaper, workspace?.papers]);

  const activeJobs = useMemo(() => workspace?.jobs.filter((job) => ACTIVE_JOB_STATUSES.has(job.status)) || [], [workspace?.jobs]);
  useEffect(() => {
    if (!activeJobs.length) return;
    const timer = window.setInterval(() => { if (!document.hidden) void load(true); }, 3_000);
    return () => window.clearInterval(timer);
  }, [activeJobs.length, load]);

  function submitSearch(event: FormEvent) {
    event.preventDefault();
    setQuery(draftQuery.trim());
  }

  function selectLibrary(id: string) {
    setExpandedPaper(null);
    setTopic("");
    navigate(`/idea-scout/${encodeURIComponent(id)}`);
  }

  function toggleSource(source: string) {
    setSources((current) => current.includes(source) ? current.filter((item) => item !== source) : [...current, source]);
  }

  function setAdvancedValue(key: AdvancedKey, value: string) {
    setAdvanced((current) => ({ ...current, [key]: value }));
  }

  async function startScout(dryRun = false) {
    if (!description.trim() && !seedFile) return;
    setStarting(true);
    try {
      const seedPayload = seedFile ? await seedFilePayload(seedFile, workspace?.search_options.max_seed_file_mb || 12) : undefined;
      const result = await ideaScoutGateway.startJob({
        description: description.trim(),
        seed_file: seedPayload,
        seed_enhance: seedEnhance,
        preset,
        sources,
        profile_llm: profileLlm,
        dynamic_anchors: dynamicAnchors,
        citation_expansion: citationExpansion,
        score,
        fulltext_rerank: score && fulltextRerank,
        fulltext_analysis: score && fulltextAnalysis,
        translate,
        import_portal: true,
        dry_run: dryRun,
        codex_cmd: codexCmd.trim(),
        codex_model: codexModel,
        ...numericPayload(advanced),
      });
      showToast(`${dryRun ? "参数预演" : "论文检索"}已进入队列 · ${result.job.job_id}`, "success");
      if (!dryRun) {
        setDescription("");
        setSeedFile(null);
        setLaunchOpen(false);
      }
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setStarting(false);
    }
  }

  async function loadPaperDetail(id: number) {
    if (paperDetails[id] || !workspace?.library) return;
    setLoadingPaper(id);
    try {
      const result = await ideaScoutGateway.article(workspace.library.library_id, id);
      setPaperDetails((current) => ({ ...current, [id]: result.paper }));
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setLoadingPaper(null);
    }
  }

  async function togglePaper(paper: IdeaScoutPaper) {
    if (expandedPaper === paper.id) {
      setExpandedPaper(null);
      return;
    }
    setExpandedPaper(paper.id);
    await loadPaperDetail(paper.id);
  }

  async function openPaperFromMap(id: number) {
    if (topic) setTopic("");
    setExpandedPaper(id);
    await loadPaperDetail(id);
  }

  async function analyzePaper(paper: IdeaScoutPaper) {
    if (!workspace?.library) return;
    const key = `analysis-${paper.id}`;
    setOperation(key);
    try {
      const result = await ideaScoutGateway.analyze(workspace.library.library_id, paper.id);
      showToast(`全文分析已进入队列 · ${result.job.job_id}`, "success");
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setOperation("");
    }
  }

  async function generateTopicMap(force = false) {
    if (!workspace?.library) return;
    setOperation("topic-map");
    try {
      const result = await ideaScoutGateway.topicMap(workspace.library.library_id, force);
      setWorkspace((current) => current ? { ...current, topic_map: result.topic_map } : current);
      showToast(result.cached ? "已载入现有主题星云图" : "主题星云图已生成", "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setOperation("");
    }
  }

  async function generateCitationMap(force = false) {
    if (!workspace?.library) return;
    setOperation("citation-map");
    try {
      const result = await ideaScoutGateway.citationMap(workspace.library.library_id, force);
      setWorkspace((current) => current ? { ...current, topic_map: result.topic_map } : current);
      showToast(result.cached ? "已载入现有引用关系" : "引用关系图已生成", "success");
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setOperation("");
    }
  }

  if (loading && !workspace) return <div className="scout-loading"><LoadingState label="正在读取论文资料库" /></div>;

  const activeTopic = workspace?.topic_map?.clusters.find((cluster) => cluster.id === topic);
  const presetLimits = workspace?.search_options?.preset_limits?.[preset];

  return (
    <div className="scout-app">
      <header className="scout-appbar">
        <button className="research-exit" type="button" onClick={() => navigate("/")}><ArrowLeft size={17} /><span>返回控制台</span></button>
        <div className="scout-brand"><span className="scout-emblem"><Radar size={20} /></span><div><strong>Idea Scout</strong><small>研究线索雷达</small></div></div>
        <div className="scout-app-actions">
          <button className="scout-module-link" type="button" onClick={() => navigate("/research")}><FlaskConical size={16} /><span>科研工作台</span></button>
          <button className="icon-button dark" type="button" aria-label="刷新论文资料库" onClick={() => void load(true)}><RefreshCw className={refreshing ? "spin" : ""} size={17} /></button>
          <Button variant="primary" onClick={() => setLaunchOpen((value) => !value)}><Plus size={16} />新建检索</Button>
        </div>
      </header>

      {error && !workspace ? <div className="scout-error-wrap"><ErrorState title="无法打开论文雷达" message={error} onRetry={() => void load(false)} /></div> : null}
      {workspace && !workspace.available ? <div className="scout-error-wrap"><ErrorState title="Idea Scout 尚未接通" message={`${workspace.reason}${workspace.root ? `（${workspace.root}）` : ""}`} onRetry={() => void load(false)} /></div> : null}

      {workspace?.available ? (
        <div className="scout-layout">
          <aside className="scout-library-rail">
            <div className="scout-rail-head"><span className="section-kicker">Research shelves</span><h1>研究资料库</h1><p>{workspace.libraries.length} 个已完成的探索方向</p></div>
            <div className="scout-library-list">
              {workspace.libraries.map((library) => (
                <button className={cn("scout-library-item", library.library_id === workspace.library?.library_id && "active")} type="button" key={library.library_id} onClick={() => selectLibrary(library.library_id)}>
                  <span className="library-signal" aria-hidden="true"><span /></span>
                  <span><strong>{library.display_name}</strong><small>{library.keep_count} 篇保留 · {library.article_count} 篇论文</small></span>
                  <ChevronDown size={14} />
                </button>
              ))}
            </div>
          </aside>

          <main className="scout-main">
            {launchOpen ? (
              <section className="scout-launch" aria-labelledby="scout-launch-title">
                <div className="scout-launch-copy"><span className="section-kicker"><Sparkles size={14} />New sweep</span><h2 id="scout-launch-title">描述你现在真正想解决的问题</h2><p>保留 Idea Scout 原有的完整检索流水线；常用设置在上方，高级参数按需展开，结果仍自动进入原资料库。</p></div>

                <div className="scout-seed-grid">
                  <textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder="例如：我关注长上下文 LLM 的 KV cache 动态压缩，希望找到能区分语义价值与压缩敏感度的机制……" />
                  <div className={cn("scout-seed-drop", seedFile && "has-file")}>
                    <Paperclip size={18} />
                    <strong>种子论文</strong>
                    <p>可上传 PDF、TXT 或 Markdown，让检索围绕已有论文展开。</p>
                    {seedFile ? <div className="scout-seed-file"><span>{seedFile.name}</span><button type="button" aria-label="移除种子论文" onClick={() => setSeedFile(null)}><X size={14} /></button></div> : <label><Upload size={14} />选择文件<input type="file" accept=".pdf,.txt,.md,.markdown" onChange={(event) => setSeedFile(event.target.files?.[0] || null)} /></label>}
                    <label className="scout-inline-check"><input type="checkbox" checked={seedEnhance} onChange={(event) => setSeedEnhance(event.target.checked)} />用 AI 提炼种子论文方向</label>
                  </div>
                </div>

                <div className="scout-launch-options scout-launch-primary-options">
                  <label><span>检索规模</span><select value={preset} onChange={(event) => setPreset(event.target.value)}><option value="frugal">轻量 · 快速验证</option><option value="balanced">均衡 · 常规探索</option><option value="exploratory">广泛 · 深度探索</option></select></label>
                  <label><span>Codex 模型</span><select value={codexModel} onChange={(event) => setCodexModel(event.target.value)}>{(workspace.search_options?.codex_models || [{ value: "", label: "使用 Codex 默认模型" }]).map((item) => <option value={item.value} key={item.value || "default"}>{item.label}</option>)}</select></label>
                </div>

                <div className="scout-source-panel">
                  <div className="scout-option-head"><div><span className="section-kicker">Sources</span><strong>论文来源</strong></div><span>{sources.length} / {SOURCE_OPTIONS.length} 已选择</span></div>
                  <div className="scout-source-presets">{workspace.search_options?.source_presets?.map((item) => <button type="button" key={`${item.label}-${item.sources.join("-")}`} title={item.description} onClick={() => setSources(item.sources)}>{item.label}</button>)}</div>
                  <div className="scout-source-chips">{SOURCE_OPTIONS.map(([key, label]) => <label className={cn("source-chip", sources.includes(key) && "selected")} key={key}><input type="checkbox" checked={sources.includes(key)} onChange={() => toggleSource(key)} />{sources.includes(key) ? <Check size={12} /> : <CircleDot size={12} />}{label}</label>)}</div>
                  {workspace.search_options?.source_items?.length ? <details className="scout-source-health"><summary>查看来源状态与限速说明</summary><div>{workspace.search_options.source_items.map((item) => <article key={item.key}><span className={cn("source-health-dot", item.configured && "ready")} /><div><strong>{item.name}</strong><p>{item.hint}</p><small>{item.state}{item.badges.length ? ` · ${item.badges.join(" · ")}` : ""}</small></div></article>)}</div></details> : null}
                </div>

                <div className="scout-pipeline-options">
                  <PipelineToggle checked={profileLlm} onChange={setProfileLlm} title="AI 生成检索画像" detail="从问题描述提炼搜索词与排除方向" />
                  <PipelineToggle checked={dynamicAnchors} onChange={setDynamicAnchors} title="动态检索锚点" detail="根据中间结果扩展检索方向" />
                  <PipelineToggle checked={citationExpansion} onChange={setCitationExpansion} title="扩展引用网络" detail="沿高价值论文补充上下游工作" />
                  <PipelineToggle checked={score} onChange={setScore} title="Codex 论文评分" detail="评估契合度、新颖性和可迁移价值" />
                  <PipelineToggle checked={score && fulltextRerank} onChange={setFulltextRerank} disabled={!score} title="全文复核并重排" detail="阅读候选全文后修正初筛得分" />
                  <PipelineToggle checked={score && fulltextAnalysis} onChange={setFulltextAnalysis} disabled={!score} title="精选论文全文分析" detail="为高分论文生成可复用研究报告" />
                  <PipelineToggle checked={translate} onChange={setTranslate} title="生成中文字段" detail="翻译摘要、机制与判断依据" />
                  <div className="scout-locked-option"><Check size={15} /><span><strong>自动存入资料库</strong><small>控制台集成模式始终开启</small></span></div>
                </div>

                <details className="scout-advanced-options">
                  <summary><span><Settings2 size={15} />高级参数</span><small>并发、各阶段上限、超时与重试</small></summary>
                  <div className="scout-advanced-grid">
                    <NumberOption label="原始采集上限" value={advanced.raw_collect_limit} placeholder={presetLimits?.raw_collect_limit} min={1} onChange={(value) => setAdvancedValue("raw_collect_limit", value)} />
                    <NumberOption label="预筛保留数" value={advanced.prefilter_keep} placeholder={presetLimits?.prefilter_keep} min={1} onChange={(value) => setAdvancedValue("prefilter_keep", value)} />
                    <NumberOption label="Codex 评分篇数" value={advanced.score_top_k} placeholder={presetLimits?.score_top_k} min={1} onChange={(value) => setAdvancedValue("score_top_k", value)} />
                    <NumberOption label="AI 并发" value={advanced.ai_concurrency} min={1} onChange={(value) => setAdvancedValue("ai_concurrency", value)} />
                    <NumberOption label="翻译并发" value={advanced.translation_concurrency} min={1} disabled={!translate} onChange={(value) => setAdvancedValue("translation_concurrency", value)} />
                    <label className="scout-command-option"><span>Codex 命令</span><input value={codexCmd} onChange={(event) => setCodexCmd(event.target.value)} /></label>
                  </div>
                  <div className="scout-advanced-group"><div><strong>全文复核重排</strong><small>{fulltextRerank && score ? "已启用" : "启用后可调整"}</small></div><div className="scout-advanced-grid four">
                    <NumberOption label="复核篇数" value={advanced.fulltext_rerank_top_k} min={1} max={200} disabled={!score || !fulltextRerank} onChange={(value) => setAdvancedValue("fulltext_rerank_top_k", value)} />
                    <NumberOption label="并发" value={advanced.fulltext_rerank_concurrency} min={1} disabled={!score || !fulltextRerank} onChange={(value) => setAdvancedValue("fulltext_rerank_concurrency", value)} />
                    <NumberOption label="超时（秒）" value={advanced.fulltext_rerank_timeout} min={60} max={3600} disabled={!score || !fulltextRerank} onChange={(value) => setAdvancedValue("fulltext_rerank_timeout", value)} />
                    <NumberOption label="最大重试" value={advanced.fulltext_rerank_max_retries} min={0} max={5} disabled={!score || !fulltextRerank} onChange={(value) => setAdvancedValue("fulltext_rerank_max_retries", value)} />
                  </div></div>
                  <div className="scout-advanced-group"><div><strong>精选论文全文分析</strong><small>{fulltextAnalysis && score ? "已启用" : "启用后可调整"}</small></div><div className="scout-advanced-grid four">
                    <NumberOption label="分析篇数" value={advanced.fulltext_top_k} min={1} max={30} disabled={!score || !fulltextAnalysis} onChange={(value) => setAdvancedValue("fulltext_top_k", value)} />
                    <NumberOption label="并发" value={advanced.fulltext_concurrency} min={1} disabled={!score || !fulltextAnalysis} onChange={(value) => setAdvancedValue("fulltext_concurrency", value)} />
                    <NumberOption label="超时（秒）" value={advanced.fulltext_timeout} min={60} max={3600} disabled={!score || !fulltextAnalysis} onChange={(value) => setAdvancedValue("fulltext_timeout", value)} />
                    <NumberOption label="最大重试" value={advanced.fulltext_max_retries} min={0} max={5} disabled={!score || !fulltextAnalysis} onChange={(value) => setAdvancedValue("fulltext_max_retries", value)} />
                  </div></div>
                </details>

                <div className="scout-launch-foot">
                  <p><strong>完整能力已保留</strong><span>种子论文、来源预设、画像、锚点、评分、全文复核、全文分析与参数上限都会传给原 Idea Scout 流水线。</span></p>
                  <div><Button variant="secondary" disabled={starting || ((!description.trim() && !seedFile) || !sources.length)} onClick={() => void startScout(true)}>预演参数</Button><Button variant="primary" busy={starting} disabled={(!description.trim() && !seedFile) || !sources.length} onClick={() => void startScout(false)}>启动论文探索<ArrowUpRight size={16} /></Button></div>
                </div>
              </section>
            ) : null}

            {workspace.library ? (
              <>
                <section className="scout-library-brief">
                  <div className="scout-radar-mark" aria-hidden="true"><span /><span /><i /></div>
                  <div className="scout-brief-copy"><span className="section-kicker">Active direction</span><h1>{workspace.library.display_name}</h1><p>{workspace.library.description || "这个资料库还没有方向说明。"}</p><div className="scout-source-line">{workspace.library.sources.map((source) => <span key={source}>{source}</span>)}<a href={`${appBasePath()}/api/idea-scout/libraries/${encodeURIComponent(workspace.library.library_id)}/export.json`}><ExternalLink size={11} />导出 JSON</a></div></div>
                  <div className="scout-brief-metrics"><div><strong>{workspace.counts.keep}</strong><span>高价值</span></div><div><strong>{workspace.counts.average_rank?.toFixed(1) || "0.0"}</strong><span>平均分</span></div><div><strong>{workspace.counts.top_rank?.toFixed(1) || "0.0"}</strong><span>最高分</span></div></div>
                </section>

                <LibraryDiagnostics workspace={workspace} />

                <KnowledgeLibraryPanel workspace={workspace} onRefresh={() => load(true)} onNavigate={navigate} />

                <TopicNebula
                  map={workspace.topic_map}
                  selectedTopic={topic}
                  busy={operation}
                  onTopic={setTopic}
                  onPaper={(id) => void openPaperFromMap(id)}
                  onGenerate={() => void generateTopicMap(false)}
                  onRegenerate={() => void generateTopicMap(true)}
                  onCitation={() => void generateCitationMap(false)}
                />

                {activeTopic ? <section className="scout-topic-context"><div><span className="section-kicker">Selected constellation</span><h2>{activeTopic.label}</h2><p>{activeTopic.rationale}</p><div>{activeTopic.keywords.map((keyword) => <span key={keyword}>{keyword}</span>)}</div></div><button type="button" onClick={() => setTopic("")}><X size={14} />清除主题筛选</button></section> : null}

                <form className="scout-filterbar" onSubmit={submitSearch}>
                  <label className="search-field"><Search size={16} /><span className="sr-only">搜索论文</span><input value={draftQuery} onChange={(event) => setDraftQuery(event.target.value)} placeholder="搜索标题、核心想法或迁移机制" /></label>
                  <select aria-label="筛选优先级" value={priority} onChange={(event) => setPriority(event.target.value)}><option value="">全部判断</option><option value="keep">高价值</option><option value="maybe">待观察</option><option value="drop">低相关</option></select>
                  <select aria-label="论文排序" value={sort} onChange={(event) => setSort(event.target.value)}><option value="rank_score">综合评分</option><option value="overall">方向契合</option><option value="novelty">理论新颖</option><option value="year">发表年份</option></select>
                  <select aria-label="每次加载数量" value={paperLimit} onChange={(event) => setPaperLimit(Number(event.target.value))}><option value={50}>前 50 篇</option><option value={100}>前 100 篇</option><option value={200}>前 200 篇</option><option value={500}>前 500 篇</option><option value={1000}>前 1000 篇</option></select>
                  <Button variant="secondary" type="submit">筛选</Button>
                  <span className="scout-result-note">显示 {workspace.counts.shown} / 匹配 {workspace.counts.matched ?? workspace.counts.total}</span>
                </form>

                {workspace.papers.length ? <div className="scout-paper-list">{workspace.papers.map((paper, index) => (
                  <PaperCard
                    paper={paper}
                    libraryId={workspace.library?.library_id || ""}
                    rank={index + 1}
                    key={paper.id}
                    expanded={expandedPaper === paper.id}
                    detail={paperDetails[paper.id]}
                    loading={loadingPaper === paper.id}
                    analyzing={operation === `analysis-${paper.id}`}
                    onToggle={() => void togglePaper(paper)}
                    onAnalyze={() => void analyzePaper(paper)}
                  />
                ))}</div> : <EmptyState icon={<FileSearch size={28} />} title="没有匹配的论文" detail="调整关键词、主题或判断筛选，资料库本身不会被修改。" />}
              </>
            ) : <EmptyState icon={<LibraryBig size={30} />} title="还没有论文资料库" detail="新建一次检索，完成后的结果会自动保存在这里。" action={<Button variant="primary" onClick={() => setLaunchOpen(true)}><Plus size={16} />开始第一次探索</Button>} />}
          </main>

          <aside className="scout-job-rail">
            <div className="scout-job-head"><div><span className="section-kicker">Pipeline</span><h2>探索进度</h2></div>{activeJobs.length ? <span className="scout-live-count">{activeJobs.length} 运行中</span> : null}</div>
            {workspace.jobs.length ? <div className="scout-job-list">{workspace.jobs.slice(0, 6).map((job) => <JobCard job={job} key={job.job_id} />)}</div> : <div className="scout-job-empty"><Radar size={22} /><strong>雷达当前安静</strong><p>开始新的检索后，采集、评分和分析进度会显示在这里。</p></div>}
            <div className="scout-root-note"><span>连接目录</span><code>{workspace.root}</code></div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}

function LibraryDiagnostics({ workspace }: { workspace: IdeaScoutWorkspace }) {
  const diagnostics = workspace.library?.diagnostics;
  if (!diagnostics) return null;
  const bySource = diagnostics.by_source || {};
  const citation = diagnostics.citation_expansion || {};
  const rows = [
    ["原始采集", diagnostics.raw_rows],
    ["去重后", diagnostics.deduped_rows],
    ["流程保留", diagnostics.kept],
    ["来源覆盖", Object.keys(bySource).length || undefined],
    ["引用扩展", Object.keys(citation).length ? "已记录" : undefined],
  ].filter((row) => row[1] != null);
  if (!rows.length) return null;
  return <section className="scout-diagnostics" aria-label="本次检索诊断"><strong>本次检索</strong>{rows.map(([label, value]) => <div key={String(label)}><span>{label}</span><b>{String(value)}</b></div>)}</section>;
}

function KnowledgeLibraryPanel({
  workspace,
  onRefresh,
  onNavigate,
}: {
  workspace: IdeaScoutWorkspace;
  onRefresh: () => Promise<void>;
  onNavigate: (path: string, options?: { replace?: boolean }) => void;
}) {
  const { showToast } = useToast();
  const [syncingZotero, setSyncingZotero] = useState(false);
  const [zoteroSettingsOpen, setZoteroSettingsOpen] = useState(false);
  const [zoteroUserId, setZoteroUserId] = useState(workspace.zotero?.web_library_id || "");
  const [zoteroApiKey, setZoteroApiKey] = useState("");
  const [savingZoteroSettings, setSavingZoteroSettings] = useState(false);
  const [localPdfBusy, setLocalPdfBusy] = useState("");
  const [localPdfSettingsOpen, setLocalPdfSettingsOpen] = useState(false);
  const [localPdfRoot, setLocalPdfRoot] = useState(workspace.zotero?.local_pdf_bridge?.download_root || "");
  const [localPdfReport, setLocalPdfReport] = useState<IdeaScoutZoteroLocalPdfReport | null>(null);
  useEffect(() => {
    if (workspace.zotero?.web_library_id) setZoteroUserId(workspace.zotero.web_library_id);
  }, [workspace.zotero?.web_library_id]);
  useEffect(() => {
    if (workspace.zotero?.local_pdf_bridge?.download_root) setLocalPdfRoot(workspace.zotero.local_pdf_bridge.download_root);
  }, [workspace.zotero?.local_pdf_bridge?.download_root]);
  useEffect(() => setLocalPdfReport(null), [workspace.library?.library_id]);
  if (!workspace.library || !workspace.knowledge) return null;
  const knowledge = workspace.knowledge;
  const zotero = workspace.zotero;
  const localPdfBridge = zotero?.local_pdf_bridge;
  const localPdfCount = zotero?.matches.filter((match) => match.has_pdf).length || 0;
  const total = Math.max(1, knowledge.paper_count);
  const libraryId = encodeURIComponent(workspace.library.library_id);
  const base = `${appBasePath()}/api/idea-scout/libraries/${libraryId}/knowledge`;
  const localPdfPluginUrl = `${appBasePath()}/api/idea-scout/zotero/local-pdf/plugin.xpi`;
  const localPdfDownloadFailures = localPdfReport?.failures.filter((failure) => failure.stage === "download").length || 0;
  const localPdfFirstFailure = localPdfReport?.failures[0];
  const coverage = [
    { label: "AI 可读", value: knowledge.coverage.ai_ready, icon: <Bot size={15} />, tone: "teal" },
    { label: "可追溯", value: knowledge.coverage.traceable, icon: <Link2 size={15} />, tone: "blue" },
    { label: "PDF 来源", value: knowledge.coverage.pdf_source, icon: <FileText size={15} />, tone: "amber" },
    { label: "本地附件", value: localPdfCount, icon: <Paperclip size={15} />, tone: "amber" },
    { label: "深度精读", value: knowledge.coverage.analysis, icon: <BookOpen size={15} />, tone: "violet" },
  ];

  async function syncZoteroCollection() {
    if (!zotero?.can_write) {
      setZoteroSettingsOpen(true);
      return;
    }
    setSyncingZotero(true);
    try {
      const preview = await ideaScoutGateway.syncZoteroCollection(
        workspace.library!.library_id,
        workspace.library!.display_name,
        false,
      );
      const plan = preview.sync;
      const action = plan.will_create_collection ? `新建专题集合“${plan.collection_name}”` : `更新专题集合“${plan.collection_name}”`;
      const localOnly = plan.matched_local_only_count
        ? `\n另有 ${plan.matched_local_only_count} 篇只在本地出现，将等待 Zotero 云同步后再加入，避免重复。`
        : "";
      const pdfPlan = plan.pdf_source_count
        ? `\n\nPDF 原文入口：新增 ${plan.pdf_to_link_count} 篇 · 已存在 ${plan.pdf_already_linked_count} 篇 · 缺少地址 ${plan.pdf_missing_count} 篇${plan.pdf_deferred_count ? ` · 暂缓 ${plan.pdf_deferred_count} 篇` : ""}`
        : `\n\nPDF 原文入口：当前论文库没有可用的 PDF 地址`;
      const confirmed = window.confirm(
        `${action}？\n\n加入已有文献：${plan.add_existing_count} 篇\n新建文献：${plan.create_count} 篇\n已经在集合中：${plan.unchanged_count} 篇${localOnly}${pdfPlan}\n\nPDF 以原文链接附件加入，不上传文件、不占 Zotero 云存储；所有写入都通过 Zotero Web API，不会修改本地数据库。`,
      );
      if (!confirmed) return;
      const executed = await ideaScoutGateway.syncZoteroCollection(
        workspace.library!.library_id,
        workspace.library!.display_name,
        true,
      );
      const result = executed.sync;
      if (result.failed_count) {
        showToast(`Zotero 专题已部分同步：文献成功 ${result.updated_item_count + result.created_item_count} 篇，PDF 原文新增 ${result.pdf_linked_count} 篇，失败 ${result.failed_count} 项。`, "error");
      } else if (result.matched_local_only_count) {
        showToast(`专题已同步，PDF 原文新增 ${result.pdf_linked_count} 篇；${result.matched_local_only_count} 篇本地文献等待 Zotero 云同步后再加入。`, "info");
      } else {
        showToast(`已同步到 Zotero 专题“${result.collection_name}”：新增 ${result.created_item_count} 篇，归类 ${result.updated_item_count} 篇，PDF 原文 ${result.pdf_linked_count} 篇。`, "success");
      }
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSyncingZotero(false);
    }
  }

  async function saveZoteroSettings(event: FormEvent) {
    event.preventDefault();
    setSavingZoteroSettings(true);
    try {
      const result = await ideaScoutGateway.saveZoteroSettings({
        library_id: zoteroUserId.trim(),
        api_key: zoteroApiKey.trim(),
        library_type: "user",
      });
      setZoteroApiKey("");
      setZoteroSettingsOpen(false);
      showToast(`Zotero 写入已启用 · User ${result.settings.web_library_id}`, "success");
      await onRefresh();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSavingZoteroSettings(false);
    }
  }

  async function clearZoteroSettings() {
    if (!window.confirm("清除这台电脑上保存的 Zotero 写入凭据？本地论文库和 Zotero 内容都不会被删除。")) return;
    setSavingZoteroSettings(true);
    try {
      await ideaScoutGateway.clearZoteroSettings();
      setZoteroApiKey("");
      setZoteroSettingsOpen(false);
      showToast("已清除本机保存的 Zotero 写入凭据", "success");
      await onRefresh();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSavingZoteroSettings(false);
    }
  }

  async function installLocalPdfBridge() {
    setLocalPdfBusy("install");
    try {
      const result = await ideaScoutGateway.installZoteroLocalPdfBridge();
      showToast(
        result.bridge.running
          ? "本地 PDF 插件已更新并连接"
          : "安装包已准备；请在 Zotero 插件管理器中从文件安装",
        result.bridge.running ? "success" : "info",
      );
      await onRefresh();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setLocalPdfBusy("");
    }
  }

  async function copyLocalPdfPluginPath() {
    if (!localPdfBridge?.plugin_path) return;
    try {
      await navigator.clipboard.writeText(localPdfBridge.plugin_path);
      showToast("插件安装路径已复制", "success");
    } catch {
      showToast(`插件位于 ${localPdfBridge.plugin_path}`, "info");
    }
  }

  async function saveLocalPdfRoot(event: FormEvent) {
    event.preventDefault();
    setLocalPdfBusy("settings");
    try {
      await ideaScoutGateway.configureZoteroLocalPdf(localPdfRoot.trim());
      setLocalPdfSettingsOpen(false);
      showToast("本地 PDF 目录已更新", "success");
      await onRefresh();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setLocalPdfBusy("");
    }
  }

  async function refreshLocalPdfBridge() {
    setLocalPdfBusy("refresh");
    try {
      const result = await ideaScoutGateway.zoteroLocalPdfStatus();
      showToast(result.bridge.available ? "Zotero 本地 PDF 插件已连接" : result.bridge.reason, result.bridge.available ? "success" : "info");
      await onRefresh();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setLocalPdfBusy("");
    }
  }

  async function syncLocalPdfs() {
    if (!localPdfBridge?.available) {
      if (!localPdfBridge?.package_ready) await installLocalPdfBridge();
      else if (localPdfBridge.manual_install_required) showToast("请先在 Zotero 插件管理器中从文件安装 XPI，再重新检测。", "info");
      else showToast(localPdfBridge.reason || "请重启 Zotero，再重新检测。", "info");
      return;
    }
    setLocalPdfBusy("sync");
    try {
      const preview = await ideaScoutGateway.syncZoteroLocalPdfs(workspace.library!.library_id, false);
      const plan = preview.sync;
      const plannedChanges = plan.create_item_count + plan.add_to_collection_count + plan.pdf_to_link_count;
      if (!plannedChanges) {
        showToast("这个专题、论文条目和本地 PDF 已经全部同步。", "info");
        return;
      }
      const zoteroPdfCount = plan.already_has_pdf_count + plan.pdf_already_linked_count;
      const confirmed = window.confirm(
        `导入到本地 Zotero？\n\n专题：${plan.collection_name}\n新建论文条目：${plan.create_item_count} 篇\n加入专题：${plan.add_to_collection_count} 篇\n已挂接到 Zotero：${zoteroPdfCount} 篇\nCodex 已补全，待挂接：${plan.recovery_ready_count} 篇\n待在线下载并挂接：${plan.to_download_count} 篇\n暂无可用 PDF 来源：${plan.missing_pdf_source_count} 篇\n\n保存到：\n${plan.library_directory}\n\n专题、条目和 PDF 均写入本机 Zotero；PDF 使用链接文件，不上传云端。`,
      );
      if (!confirmed) return;
      const executed = await ideaScoutGateway.syncZoteroLocalPdfs(workspace.library!.library_id, true);
      const result = executed.sync;
      setLocalPdfReport(result);
      if (result.failed_count) {
        showToast(`本地入库完成一部分：挂接 PDF ${result.linked_count} 篇，${result.failed_count} 项仍需处理。详情已显示在入库回执中。`, "info");
      } else {
        showToast(`已导入本地 Zotero：新建 ${result.created_item_count} 篇，归入专题 ${result.added_to_collection_count} 篇，挂接 PDF ${result.linked_count} 篇。`, "success");
      }
      await onRefresh();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setLocalPdfBusy("");
    }
  }

  async function startCodexPdfRecovery() {
    setLocalPdfBusy("codex");
    try {
      const preview = await ideaScoutGateway.startCodexPdfRecovery(workspace.library!.library_id, false);
      const plan = preview.task;
      if (!plan.recovery_count) {
        showToast("这批论文的本地 PDF 已经全部就绪，不需要 Codex 补全。", "info");
        return;
      }
      const confirmed = window.confirm(
        `交给 Codex 补全 PDF？\n\n待查找：${plan.recovery_count} 篇\n已在本地：${plan.already_has_pdf_count + plan.ready_on_disk_count} 篇\n\n保存到：\n${plan.working_directory}\n\nCodex 只会下载核验过的开放版本，优先使用 arXiv 和官方开放仓库；不会绕过付费墙、登录、验证码或安全挑战。`,
      );
      if (!confirmed) return;
      const launched = await ideaScoutGateway.startCodexPdfRecovery(workspace.library!.library_id, true);
      if (!launched.task.launched || !launched.task.session_key) {
        showToast("没有需要启动的 PDF 补全任务。", "info");
        return;
      }
      showToast(`Codex 已开始补全 ${launched.task.recovery_count} 篇开放 PDF`, "success");
      onNavigate(`/sessions/${encodeURIComponent(launched.task.session_key)}`);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setLocalPdfBusy("");
    }
  }

  return (
    <section className="scout-knowledge-vault" aria-labelledby="knowledge-vault-title">
      <div className="knowledge-vault-copy">
        <span className="section-kicker"><Archive size={14} />Knowledge library</span>
        <h2 id="knowledge-vault-title">把检索结果装订成可继续使用的论文库</h2>
        <p>每篇论文都保留来源、评价和分析上下文，可直接交给 AI 阅读；同步到 Zotero 时也会挂接可用的 PDF 原文。原始资料库不会被改写。</p>
        <div className={cn("zotero-connection", zotero?.available && "connected", zotero?.running && "live")}>
          <span className="zotero-connection-mark"><Database size={17} /></span>
          <div className="zotero-connection-copy">
            <span>{zotero?.running ? "Zotero Local API" : zotero?.available ? "Zotero local snapshot" : "Zotero connector"}</span>
            <strong>{zotero?.available ? "本地 Zotero 已连接" : "尚未找到本地 Zotero"}</strong>
            <small>{zotero?.available ? `${zotero.item_count} 个文献条目 · ${zotero.attachment_count} 个附件 · ${zotero.fulltext_count} 份全文索引` : zotero?.reason || "启动 Zotero 后可自动发现本地资料库"}</small>
            <button className="zotero-settings-link" type="button" onClick={() => setZoteroSettingsOpen((value) => !value)}><KeyRound size={11} />{zotero?.can_write ? "管理 Web API（可选）" : "Web API（可选）"}</button>
          </div>
          {zotero?.available ? <div className="zotero-match-count"><strong>{zotero.matched_count}</strong><span>/ {zotero.paper_count} 已匹配</span></div> : null}
          {zotero?.collections.length ? <div className="zotero-collection-line">{zotero.collections.slice(0, 3).map((collection) => <span key={collection.key}>{collection.name}<small>{collection.item_count}</small></span>)}</div> : null}
        </div>
        {zoteroSettingsOpen ? <form className="zotero-pass-card" onSubmit={(event) => void saveZoteroSettings(event)}>
          <header className="zotero-pass-head">
            <span className="zotero-pass-seal"><LockKeyhole size={17} /></span>
            <div><span>Zotero write pass</span><strong>馆藏通行证</strong><p>验证后保存在这台电脑；API Key 不会回传到页面。</p></div>
            <button className="icon-button subtle" type="button" aria-label="关闭 Zotero 配置" onClick={() => setZoteroSettingsOpen(false)}><X size={15} /></button>
          </header>
          <div className="zotero-pass-fields">
            <label><span>User ID</span><input inputMode="numeric" autoComplete="off" value={zoteroUserId} placeholder="例如 20039969" onChange={(event) => setZoteroUserId(event.target.value.replace(/\D/g, ""))} /></label>
            <label><span>Private API Key</span><input type="password" autoComplete="new-password" value={zoteroApiKey} placeholder={zotero?.can_write ? "已安全保存；留空则继续使用" : "粘贴新建的私有密钥"} onChange={(event) => setZoteroApiKey(event.target.value)} /></label>
          </div>
          <div className="zotero-pass-foot">
            <p><ShieldCheck size={13} /><span>{zotero?.credential_protection === "windows_dpapi" ? "Windows 当前用户加密" : zotero?.credential_source === "environment" ? "由服务环境提供" : "本机受限存储"} · 仅需个人文库读写权限</span><a href="https://www.zotero.org/settings/keys/new" target="_blank" rel="noreferrer">创建密钥<ExternalLink size={10} /></a></p>
            <div>{zotero?.credentials_persisted ? <Button variant="ghost" type="button" disabled={savingZoteroSettings} onClick={() => void clearZoteroSettings()}><Trash2 size={14} />清除</Button> : null}<Button variant="primary" type="submit" busy={savingZoteroSettings} disabled={!zoteroUserId.trim() || (!zoteroApiKey.trim() && !zotero?.can_write)}>验证并保存</Button></div>
          </div>
        </form> : null}
        <section className={cn("local-pdf-bridge", localPdfBridge?.available && "connected", localPdfBridge?.manual_install_required && "manual", localPdfBridge?.restart_required && "restart") } aria-label="Zotero 本地 PDF">
          <div className="local-pdf-bridge-head">
            <span className="local-pdf-spool"><Paperclip size={16} /></span>
            <div><span>Local library bridge</span><strong>本地 Zotero 入库</strong><small>{localPdfBridge?.available ? `插件 ${localPdfBridge.version} 已连接 · 无需 Web API` : localPdfBridge?.reason || "安装插件后可在本机创建专题、条目并挂接 PDF"}</small></div>
            <span className="local-pdf-state"><i />{localPdfBridge?.available ? "已连接" : localPdfBridge?.manual_install_required ? "待确认安装" : localPdfBridge?.restart_required ? "待重启" : localPdfBridge?.registered && !localPdfBridge.enabled ? "未启用" : localPdfBridge?.package_ready ? "待检测" : "未准备"}</span>
          </div>
          <div className="local-pdf-route" aria-label="本地 PDF 处理流程">
            <div><span>01</span><strong>{knowledge.paper_count}</strong><small>论文条目</small></div>
            <i aria-hidden="true" />
            <div><span>02</span><strong>{zotero?.matched_count || 0}</strong><small>Zotero 匹配</small></div>
            <i aria-hidden="true" />
            <div><span>03</span><strong>{localPdfCount}</strong><small>本地可读</small></div>
          </div>
          <div className="local-pdf-controls">
            <p title={localPdfBridge?.download_root}>{localPdfBridge?.download_root || "尚未设置本地 PDF 目录"}</p>
            <div>
              <Button variant="ghost" disabled={Boolean(localPdfBusy)} onClick={() => setLocalPdfSettingsOpen((value) => !value)}><Settings2 size={14} />目录</Button>
              <Button className="local-pdf-codex-action" variant="secondary" busy={localPdfBusy === "codex"} disabled={Boolean(localPdfBusy)} onClick={() => void startCodexPdfRecovery()}><Sparkles size={14} />Codex 补全</Button>
              {!localPdfBridge?.package_ready ? <Button variant="secondary" busy={localPdfBusy === "install"} disabled={Boolean(localPdfBusy)} onClick={() => void installLocalPdfBridge()}><Download size={14} />准备插件包</Button> : !localPdfBridge.available ? <Button variant="secondary" busy={localPdfBusy === "refresh"} disabled={Boolean(localPdfBusy)} onClick={() => void refreshLocalPdfBridge()}><RefreshCw size={14} />重新检测</Button> : <Button variant="primary" busy={localPdfBusy === "sync"} disabled={Boolean(localPdfBusy)} onClick={() => void syncLocalPdfs()}><Database size={14} />导入专题和 PDF</Button>}
            </div>
          </div>
          {localPdfReport ? <div className={cn("local-pdf-receipt", localPdfReport.failed_count ? "partial" : "complete")} role="status" aria-live="polite">
            <span className="local-pdf-receipt-mark">{localPdfReport.failed_count ? <CircleDot size={15} /> : <Check size={15} />}</span>
            <div className="local-pdf-receipt-copy">
              <span>Last local import · 入库回执</span>
              <strong>{localPdfReport.failed_count ? "专题已入库，部分 PDF 仍待获取" : "专题与 PDF 已完成本地入库"}</strong>
              <p>新建 {localPdfReport.created_item_count} 篇 · 归入专题 {localPdfReport.added_to_collection_count} 篇 · 挂接 PDF {localPdfReport.linked_count} 篇{localPdfReport.fallback_download_count ? ` · 开放镜像补齐 ${localPdfReport.fallback_download_count} 篇` : ""}</p>
              {localPdfFirstFailure ? <small title={localPdfFirstFailure.message}>待处理 {localPdfReport.failed_count} 项{localPdfDownloadFailures ? `，其中下载受限 ${localPdfDownloadFailures} 篇` : ""} · 论文 #{localPdfFirstFailure.article_id}：{localPdfFirstFailure.message}</small> : null}
            </div>
            <div className="local-pdf-receipt-count"><strong>{localPdfReport.downloaded_count + localPdfReport.reused_file_count}</strong><span>/ {localPdfReport.to_download_count + localPdfReport.recovery_ready_count}</span><small>本次 PDF 就绪</small></div>
          </div> : null}
          {localPdfBridge?.manual_install_required ? <div className="local-pdf-install-guide">
            <div><strong>只需在 Zotero 确认一次</strong><p>工具 → 插件 → 右上角齿轮 → 从文件安装，然后选择这个 XPI。安装完成后回到这里重新检测。</p></div>
            <code title={localPdfBridge.plugin_path}>{localPdfBridge.plugin_path}</code>
            <div><a className="button button-secondary" href={localPdfPluginUrl} download="clideck-local-pdf-bridge.xpi"><Download size={14} />下载 XPI</a><Button variant="ghost" type="button" onClick={() => void copyLocalPdfPluginPath()}><Copy size={14} />复制路径</Button></div>
          </div> : null}
          {localPdfSettingsOpen ? <form className="local-pdf-settings" onSubmit={(event) => void saveLocalPdfRoot(event)}><label><span>本地 PDF 根目录</span><input value={localPdfRoot} onChange={(event) => setLocalPdfRoot(event.target.value)} placeholder="C:\\Users\\你\\Documents\\CliDeck Papers" /></label><Button variant="secondary" type="submit" busy={localPdfBusy === "settings"} disabled={!localPdfRoot.trim()}>保存目录</Button></form> : null}
        </section>
        <div className="knowledge-vault-actions">
          <a className="knowledge-action primary" href={`${base}/export.zip`}><Download size={15} /><span><strong>下载 AI 知识包</strong><small>Markdown · 清单 · 引用</small></span></a>
          <a className="knowledge-action" href={`${base}/${zotero?.available ? "zotero-missing.bib" : "zotero.bib"}`}><Database size={15} /><span><strong>{zotero?.available ? `导出 ${zotero.missing_count} 篇缺失项` : "导入 Zotero"}</strong><small>{zotero?.available ? `已匹配 ${zotero.matched_count} 篇 · BibTeX` : "BibTeX"}</small></span></a>
          <button className={cn("knowledge-action", "zotero-sync-action", zotero?.can_write && "ready")} type="button" disabled={syncingZotero} onClick={() => void syncZoteroCollection()}>{syncingZotero ? <LoaderCircle className="spin" size={15} /> : <Upload size={15} />}<span><strong>{zotero?.can_write ? "可选：Web API 同步" : "可选：配置 Web API"}</strong><small>{zotero?.can_write ? "用于跨设备同步元数据" : "本地入库无需配置"}</small></span></button>
          <a className="knowledge-action compact" href={`${base}/references.csl.json`}><Braces size={15} /><span><strong>CSL JSON</strong><small>结构化元数据</small></span></a>
        </div>
      </div>
      <div className="knowledge-binding" aria-label="论文资产覆盖情况">
        <div className="knowledge-binding-head"><span>知识装订线</span><small>LOCAL-FIRST · {knowledge.schema.split("/").at(-1)?.toUpperCase()}</small></div>
        <div className="knowledge-binding-stages">
          {coverage.map((item, index) => <div className={`knowledge-stage tone-${item.tone}`} key={item.label}>
            <span className="knowledge-stage-index">{String(index + 1).padStart(2, "0")}</span>
            <span className="knowledge-stage-icon">{item.icon}</span>
            <div><strong>{item.label}</strong><small>{item.value} / {knowledge.paper_count} 篇</small></div>
            <span className="knowledge-stage-meter"><i style={{ width: `${Math.round(item.value / total * 100)}%` }} /></span>
          </div>)}
        </div>
        <p><span />{localPdfBridge?.available ? "本地插件会直接创建专题和论文条目，并以链接文件挂接 PDF；全程不依赖 Web API，也不占 Zotero 云存储。" : zotero?.running ? "Zotero 已运行；安装本地插件后即可直接写入专题、条目和 PDF。" : zotero?.available ? "Zotero 未运行，当前使用只读 SQLite 快照；启动后可启用全本地写入。" : "未连接 Zotero 时仍可使用标准 BibTeX 与 CSL JSON 导入。"}</p>
      </div>
    </section>
  );
}

function PipelineToggle({ checked, onChange, title, detail, disabled = false }: {
  checked: boolean;
  onChange: (value: boolean) => void;
  title: string;
  detail: string;
  disabled?: boolean;
}) {
  return <label className={cn("scout-pipeline-toggle", checked && "selected", disabled && "disabled")}><input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} /><span className="pipeline-check">{checked ? <Check size={13} /> : <CircleDot size={13} />}</span><span><strong>{title}</strong><small>{detail}</small></span></label>;
}

function NumberOption({ label, value, onChange, min, max, placeholder, disabled = false }: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  min: number;
  max?: number;
  placeholder?: number;
  disabled?: boolean;
}) {
  return <label><span>{label}</span><input type="number" value={value} min={min} max={max} placeholder={placeholder == null ? "" : String(placeholder)} disabled={disabled} onChange={(event) => onChange(event.target.value)} /></label>;
}

function TopicNebula({ map, selectedTopic, busy, onTopic, onPaper, onGenerate, onRegenerate, onCitation }: {
  map: IdeaScoutTopicMap | null;
  selectedTopic: string;
  busy: string;
  onTopic: (topic: string) => void;
  onPaper: (id: number) => void;
  onGenerate: () => void;
  onRegenerate: () => void;
  onCitation: () => void;
}) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const drag = useRef<{ id: number; pointerId: number; startX: number; startY: number; moved: boolean } | null>(null);
  const interactionHeat = useRef(0);
  const particles = useRef<Record<number, NebulaParticle>>({});
  const nodeGroupElements = useRef<Record<number, SVGGElement | null>>({});
  const linkElements = useRef<Record<number, SVGPathElement | null>>({});
  const [positions, setPositions] = useState<Record<number, { x: number; y: number }>>({});
  const [hoveredPaper, setHoveredPaper] = useState<number | null>(null);
  const [motionEnabled, setMotionEnabled] = useState(true);
  const tones = ["#37b8aa", "#6397e6", "#e5ad4e", "#d274a5", "#9a86df"];

  const links = useMemo(() => {
    if (!map) return [];
    if (map.paper_links.length) return map.paper_links.map((link) => ({ ...link, citation: true }));
    return map.clusters.flatMap((cluster) => {
      const points = map.paper_points.filter((point) => point.cluster_id === cluster.id).sort((a, b) => b.rank_score - a.rank_score);
      if (points.length < 2) return [];
      return points.slice(1).map((point) => ({ source_id: points[0].id, target_id: point.id, provider: "theme", citation: false }));
    });
  }, [map]);

  const mapKey = useMemo(() => map ? JSON.stringify({
    points: map.paper_points.map((point) => [point.id, point.cluster_id, point.x, point.y, point.size]),
    links: links.map((link) => [link.source_id, link.target_id, link.citation]),
  }) : "empty", [links, map]);
  const pointById = useMemo(() => new Map((map?.paper_points || []).map((point) => [point.id, point])), [map]);
  const clusterById = useMemo(() => new Map((map?.clusters || []).map((cluster) => [cluster.id, cluster])), [map]);
  const particleClusterCenters = useMemo(() => Object.fromEntries((map?.paper_points || []).map((point) => {
    const cluster = clusterById.get(point.cluster_id);
    return [point.id, { x: (cluster?.x || 50) * 10, y: (cluster?.y || 50) * 6.2 }];
  })), [clusterById, map]);
  const hoveredNeighbors = useMemo(() => {
    const neighbors = new Set<number>();
    if (hoveredPaper == null) return neighbors;
    for (const link of links) {
      if (link.source_id === hoveredPaper) neighbors.add(link.target_id);
      if (link.target_id === hoveredPaper) neighbors.add(link.source_id);
    }
    return neighbors;
  }, [hoveredPaper, links]);
  const hovered = hoveredPaper == null ? null : pointById.get(hoveredPaper) || null;

  function paintNebula() {
    for (const [rawId, particle] of Object.entries(particles.current)) {
      const id = Number(rawId);
      nodeGroupElements.current[id]?.setAttribute("transform", nebulaNodeTransform(particle));
    }
    links.forEach((link, index) => {
      const source = particles.current[link.source_id];
      const target = particles.current[link.target_id];
      if (source && target) linkElements.current[index]?.setAttribute("d", nebulaLinkPath(source, target, index, link.citation));
    });
  }

  useEffect(() => {
    const initialParticles: Record<number, NebulaParticle> = {};
    const initialPositions: Record<number, { x: number; y: number }> = {};
    for (const point of map?.paper_points || []) {
      const x = point.x * 10;
      const y = point.y * 6.2;
      initialParticles[point.id] = {
        x,
        y,
        vx: 0,
        vy: 0,
        anchorX: x,
        anchorY: y,
        phase: ((point.id * 0.61803398875) % 1) * Math.PI * 2,
      };
      initialPositions[point.id] = { x, y };
    }
    particles.current = initialParticles;
    setPositions(initialPositions);

    const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    setMotionEnabled(!reducedMotion);
    if (reducedMotion || !map?.paper_points.length) return undefined;

    const requestFrame = window.requestAnimationFrame?.bind(window)
      || ((callback: FrameRequestCallback) => window.setTimeout(() => callback(performance.now()), 16));
    const cancelFrame = window.cancelAnimationFrame?.bind(window) || window.clearTimeout.bind(window);
    let frameId: number | null = null;
    let lastTime = performance.now();
    let inViewport = true;
    let stopped = false;

    const isActive = () => inViewport && !document.hidden;
    const schedule = () => {
      if (stopped || !isActive() || frameId != null) return;
      frameId = requestFrame(tick);
    };

    function tick(time: number) {
      frameId = null;
      if (!isActive()) return;
      const elapsed = time - lastTime;
      const frameState = { dragging: drag.current != null, interactionHeat: interactionHeat.current };
      if (!shouldPaintNebulaFrame(elapsed, frameState)) {
        schedule();
        return;
      }
      const delta = Math.max(0.45, Math.min(2, elapsed / 16.67 || 1));
      lastTime = time;
      stepNebulaSimulation({
        particles: particles.current,
        links,
        clusterCenters: particleClusterCenters,
        delta,
        time,
        draggedId: drag.current?.id,
        interactionHeat: interactionHeat.current,
      });
      interactionHeat.current = drag.current ? 1 : interactionHeat.current * Math.pow(0.965, delta);
      paintNebula();
      schedule();
    }

    const resumeIfVisible = () => {
      if (!isActive()) {
        if (frameId != null) cancelFrame(frameId);
        frameId = null;
        return;
      }
      lastTime = performance.now();
      schedule();
    };

    const observer = typeof IntersectionObserver === "undefined" || !svgRef.current
      ? null
      : new IntersectionObserver(([entry]) => {
        inViewport = entry?.isIntersecting ?? true;
        resumeIfVisible();
      }, { rootMargin: "80px 0px" });
    if (svgRef.current) observer?.observe(svgRef.current);
    document.addEventListener("visibilitychange", resumeIfVisible);

    schedule();
    return () => {
      stopped = true;
      observer?.disconnect();
      document.removeEventListener("visibilitychange", resumeIfVisible);
      if (frameId != null) cancelFrame(frameId);
    };
  }, [mapKey]);

  function svgPoint(event: ReactPointerEvent<SVGCircleElement>) {
    const rect = svgRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return { x: (event.clientX - rect.left) * 1000 / rect.width, y: (event.clientY - rect.top) * 620 / rect.height };
  }

  function startDrag(event: ReactPointerEvent<SVGCircleElement>, id: number) {
    const point = svgPoint(event);
    drag.current = { id, pointerId: event.pointerId, startX: point.x, startY: point.y, moved: false };
    interactionHeat.current = 1;
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: ReactPointerEvent<SVGCircleElement>, id: number) {
    if (!drag.current || drag.current.id !== id) return;
    const point = svgPoint(event);
    drag.current.moved ||= Math.hypot(point.x - drag.current.startX, point.y - drag.current.startY) > 5;
    const x = Math.max(20, Math.min(980, point.x));
    const y = Math.max(20, Math.min(600, point.y));
    dragNebulaParticle({ particles: particles.current, links, id, x, y });
    interactionHeat.current = 1;
    paintNebula();
  }

  function endDrag(event: ReactPointerEvent<SVGCircleElement>, id: number) {
    if (!drag.current || drag.current.id !== id) return;
    const shouldOpen = !drag.current.moved;
    drag.current = null;
    try { event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* pointer may already be released */ }
    if (shouldOpen) onPaper(id);
  }

  function paperPointerHandlers(id: number) {
    return {
      onPointerEnter: () => setHoveredPaper(id),
      onPointerLeave: () => setHoveredPaper((current) => current === id ? null : current),
      onPointerDown: (event: ReactPointerEvent<SVGCircleElement>) => startDrag(event, id),
      onPointerMove: (event: ReactPointerEvent<SVGCircleElement>) => moveDrag(event, id),
      onPointerUp: (event: ReactPointerEvent<SVGCircleElement>) => endDrag(event, id),
      onPointerCancel: () => { drag.current = null; },
    };
  }

  return <section className="scout-nebula-panel" aria-label="论文主题星云图">
    <header><div><span className="section-kicker"><GitBranch size={13} />Research constellation</span><h2>主题星云图</h2><p>{map?.summary || "把论文按研究主题聚合，并叠加真实引用关系。生成前不会触发任何额外任务。"}</p></div><div><Button variant="secondary" busy={busy === "topic-map"} onClick={map ? onRegenerate : onGenerate}><Radar size={15} />{map ? "重新生成" : "生成星云图"}</Button>{map ? <Button variant="secondary" busy={busy === "citation-map"} onClick={onCitation}><GitBranch size={15} />{map.map_link_kind === "citation" ? "刷新引用关系" : "生成引用关系"}</Button> : null}</div></header>
    {map?.clusters.length ? <>
      <div className="scout-nebula-stage">
        <div className="nebula-instrument"><span><i className={cn(motionEnabled && "live")} />{motionEnabled ? "动态布局" : "静态布局"}</span><span>{map.clusters.length} THEMES · {map.paper_points.length} PAPERS</span></div>
        <div className={cn("nebula-readout", hovered && "visible")} aria-live="polite"><span>{hovered ? clusterById.get(hovered.cluster_id)?.label : "论文信号"}</span><strong>{hovered?.title || "将指针移到节点上查看论文"}</strong>{hovered ? <small>{hovered.year || "年份未知"}{hovered.venue ? ` · ${hovered.venue}` : ""} · 综合 {hovered.rank_score.toFixed(1)}</small> : null}</div>
        <svg ref={svgRef} viewBox="0 0 1000 620" role="img" aria-label="可拖动的论文主题星云图">
          <defs>
            <radialGradient id="nebula-field" cx="50%" cy="46%" r="62%"><stop offset="0" stopColor="#193d4e" /><stop offset=".58" stopColor="#102b3d" /><stop offset="1" stopColor="#071a29" /></radialGradient>
            <linearGradient id="nebula-sweep-gradient" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stopColor="#67d2c4" stopOpacity="0" /><stop offset=".72" stopColor="#67d2c4" stopOpacity=".04" /><stop offset="1" stopColor="#9cece3" stopOpacity=".38" /></linearGradient>
            {tones.map((tone, index) => <radialGradient id={`nebula-node-${index}`} key={tone} cx="35%" cy="30%" r="70%"><stop offset="0" stopColor="#f7ffff" /><stop offset=".2" stopColor={tone} /><stop offset="1" stopColor={tone} stopOpacity=".58" /></radialGradient>)}
            <filter id="nebula-glow"><feGaussianBlur stdDeviation="9" /></filter>
          </defs>
          <rect className="nebula-field" width="1000" height="620" fill="url(#nebula-field)" />
          <g className="nebula-grid"><circle cx="500" cy="310" r="260" /><circle cx="500" cy="310" r="170" /><circle cx="500" cy="310" r="85" /><line x1="80" y1="310" x2="920" y2="310" /><line x1="500" y1="45" x2="500" y2="575" /></g>
          <g className="nebula-sweep"><line x1="500" y1="310" x2="890" y2="115" stroke="url(#nebula-sweep-gradient)" /><circle cx="500" cy="310" r="4" /></g>
          <g className="nebula-clouds">{map.clusters.map((cluster) => {
            const color = tones[(cluster.tone || 0) % tones.length];
            const cx = cluster.x * 10;
            const cy = cluster.y * 6.2;
            const rx = Math.max(48, Math.min(105, 34 + Math.sqrt(cluster.article_count || 1) * 14));
            const ry = Math.max(30, Math.min(62, 24 + Math.sqrt(cluster.article_count || 1) * 8));
            const labelWidth = Math.max(92, Math.min(190, cluster.label.length * 15));
            return <g className={cn("nebula-cluster", selectedTopic === cluster.id && "active", selectedTopic && selectedTopic !== cluster.id && "dimmed")} role="button" tabIndex={0} aria-label={`${cluster.label}，${cluster.article_count} 篇论文`} key={cluster.id} onClick={() => onTopic(selectedTopic === cluster.id ? "" : cluster.id)} onKeyDown={(event) => { if (event.key === "Enter") onTopic(selectedTopic === cluster.id ? "" : cluster.id); }} style={{ "--nebula-color": color } as CSSProperties}><ellipse className="nebula-glow" cx={cx} cy={cy} rx={rx} ry={ry} filter="url(#nebula-glow)" /><ellipse className="nebula-cloud-orbit" cx={cx} cy={cy} rx={rx + 8} ry={ry + 8} /><ellipse className="nebula-cloud" cx={cx} cy={cy} rx={rx} ry={ry} /><rect className="nebula-label-plate" x={cx - labelWidth / 2} y={cy - ry - 37} width={labelWidth} height="36" rx="6" /><text className="nebula-cluster-label" x={cx} y={cy - ry - 21}>{cluster.label}</text><text className="nebula-cluster-count" x={cx} y={cy - ry - 8}>{cluster.article_count} 篇 · 均分 {cluster.avg_rank.toFixed(1)}</text></g>;
          })}</g>
          <g className="nebula-links">{links.map((link, index) => {
            const source = particles.current[link.source_id] || positions[link.source_id];
            const target = particles.current[link.target_id] || positions[link.target_id];
            if (!source || !target) return null;
            const sourcePoint = pointById.get(link.source_id);
            const targetPoint = pointById.get(link.target_id);
            const active = !selectedTopic || sourcePoint?.cluster_id === selectedTopic || targetPoint?.cluster_id === selectedTopic;
            const hoverConnected = hoveredPaper == null || link.source_id === hoveredPaper || link.target_id === hoveredPaper;
            return <path ref={(element) => { linkElements.current[index] = element; }} className={cn(link.citation ? "citation" : "theme", !active && "dimmed", active && hoveredPaper != null && hoverConnected && "focused", active && hoveredPaper != null && !hoverConnected && "hover-muted")} key={`${link.source_id}-${link.target_id}-${index}`} d={nebulaLinkPath(source, target, index, link.citation)}><title>{link.provider || (link.citation ? "引用关系" : "主题关系")}</title></path>;
          })}</g>
          <g className="nebula-papers">{map.paper_points.map((point) => {
            const position = particles.current[point.id] || positions[point.id] || { x: point.x * 10, y: point.y * 6.2 };
            const color = tones[(point.cluster_tone || 0) % tones.length];
            const radius = Math.max(6, Math.min(13, point.size || 7));
            const isHovered = hoveredPaper === point.id;
            const isConnected = hoveredNeighbors.has(point.id);
            const dimmed = Boolean(selectedTopic && point.cluster_id !== selectedTopic);
            return <g ref={(element) => { nodeGroupElements.current[point.id] = element; }} transform={nebulaNodeTransform(position)} key={point.id} className={cn("nebula-paper-group", isHovered && "hovered", isConnected && "connected", dimmed && "dimmed")} style={{ "--nebula-color": color } as CSSProperties}><circle className="nebula-paper-halo" cx="0" cy="0" r={radius + 7} /><circle className="nebula-paper-hit" cx="0" cy="0" r={radius + 8} aria-hidden="true" focusable="false" {...paperPointerHandlers(point.id)} /><circle className={cn("nebula-paper", `priority-${point.priority}`)} cx="0" cy="0" r={radius} tabIndex={0} role="link" aria-label={`${point.title}，评分 ${point.rank_score.toFixed(1)}`} fill={`url(#nebula-node-${(point.cluster_tone || 0) % tones.length})`} {...paperPointerHandlers(point.id)} onFocus={() => setHoveredPaper(point.id)} onBlur={() => setHoveredPaper((current) => current === point.id ? null : current)} onKeyDown={(event) => { if (event.key === "Enter") onPaper(point.id); }}><title>{point.title}{point.year ? ` · ${point.year}` : ""} · 综合 ${point.rank_score.toFixed(1)}</title></circle></g>;
          })}</g>
        </svg>
      </div>
      <footer><span><i className="legend-dot keep" />高价值论文</span><span><i className="legend-line" />{map.map_link_kind === "citation" ? `${map.citation_edge_count} 条引用关系` : "主题关联"}</span><span>点主题筛选 · 点论文展开 · 拖动整理</span><strong>覆盖 {map.covered_article_count} 篇论文</strong></footer>
    </> : <div className="scout-nebula-empty"><Radar size={27} /><div><strong>这个资料库还没有星云图</strong><p>点击“生成星云图”会调用原 Idea Scout 的主题聚类能力，结果也会保存在原项目中。</p></div></div>}
  </section>;
}

function nebulaLinkPath(source: { x: number; y: number }, target: { x: number; y: number }, index: number, citation: boolean) {
  const dx = target.x - source.x;
  const dy = target.y - source.y;
  const distance = Math.max(1, Math.hypot(dx, dy));
  const bend = (citation ? 9 : 4) * ((index % 5) - 2) / 2;
  const controlX = (source.x + target.x) / 2 - dy / distance * bend;
  const controlY = (source.y + target.y) / 2 + dx / distance * bend;
  return `M ${source.x.toFixed(2)} ${source.y.toFixed(2)} Q ${controlX.toFixed(2)} ${controlY.toFixed(2)} ${target.x.toFixed(2)} ${target.y.toFixed(2)}`;
}

function PaperCard({ paper, libraryId, rank, expanded, detail, loading, analyzing, onToggle, onAnalyze }: {
  paper: IdeaScoutPaper;
  libraryId: string;
  rank: number;
  expanded: boolean;
  detail?: IdeaScoutPaperDetail;
  loading: boolean;
  analyzing: boolean;
  onToggle: () => void;
  onAnalyze: () => void;
}) {
  const signal = `${Math.max(3, Math.min(100, paper.rank_score * 10))}%`;
  const report = detail ? preferredReport(detail) : "";
  return (
    <article className={cn("scout-paper-card", expanded && "expanded")} data-paper-id={paper.id} style={{ "--paper-signal": signal } as CSSProperties}>
      <span className="paper-rank">{String(rank).padStart(2, "0")}</span>
      <div className="paper-card-main">
        <header><span className={cn("paper-priority", `priority-${paper.priority}`)}>{paper.priority === "keep" ? "高价值" : paper.priority === "drop" ? "低相关" : "待观察"}</span><span>{paper.year || "年份未知"}{paper.venue ? ` · ${paper.venue}` : ""}</span>{paper.knowledge?.ai_ready ? <span className="paper-knowledge-state"><Bot size={11} />AI 可读</span> : null}{paper.zotero?.linked ? <span className="paper-zotero-state"><Database size={11} />已在 Zotero</span> : null}{paper.analysis_status && paper.analysis_status !== "not_requested" ? <span className="paper-analysis-state">全文 {paper.analysis_status}</span> : null}{paper.topics?.slice(0, 2).map((topic) => <span className="paper-topic-chip" key={topic.id}>{topic.label}</span>)}</header>
        <button className="paper-title-button" type="button" aria-expanded={expanded} onClick={onToggle}><h2>{paper.title}</h2><ChevronDown size={18} /></button>
        <p className="paper-idea">{paper.idea_core || paper.abstract || "尚未生成核心想法摘要。"}</p>
        <div className="paper-signal-track"><span /></div>
        <div className="paper-score-row"><strong>{paper.rank_score.toFixed(1)}</strong><span>综合</span><strong>{paper.score_overall_fit.toFixed(1)}</strong><span>契合</span><strong>{paper.score_theory_novelty.toFixed(1)}</strong><span>新颖</span></div>
        {expanded ? (
          <div className="paper-expanded">
            {loading ? <LoadingState label="正在读取论文分析" /> : <>
              <div className="paper-field-grid"><section><span>可迁移机制</span><p>{paper.transferable_mechanism || "暂无"}</p></section><section><span>为什么值得看</span><p>{paper.fit_reason || "暂无"}</p></section><section><span>风险与限制</span><p>{paper.risk_or_limitation || "暂无"}</p></section><section><span>作者</span><p>{paper.authors.join("、") || "暂无作者信息"}</p></section></div>
              {paper.abstract && paper.abstract !== paper.idea_core ? <details className="paper-abstract"><summary>查看论文摘要</summary><p>{paper.abstract}</p></details> : null}
              <ScoreDetails paper={paper} />
              <FulltextReview paper={paper} />
              {detail && Object.keys(detail.research_fields || {}).length ? <ResearchFields fields={detail.research_fields} /> : null}
              {report ? <details className="paper-report"><summary><BookOpen size={15} />查看全文分析报告</summary><div className="markdown-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{report}</ReactMarkdown></div></details> : null}
            </>}
          </div>
        ) : null}
      </div>
      <div className="paper-card-actions">{paper.url ? <a className="icon-button" href={paper.url} target="_blank" rel="noreferrer" aria-label="打开论文原文"><ExternalLink size={16} /></a> : null}{paper.zotero?.zotero_uri ? <a className="paper-zotero-action" href={paper.zotero.zotero_uri}><Database size={14} />Zotero</a> : null}<a className="paper-asset-action" href={`${appBasePath()}/api/idea-scout/libraries/${encodeURIComponent(libraryId)}/articles/${paper.id}/knowledge.md`}><FileText size={14} />AI 卡片</a><Button variant="secondary" busy={analyzing} onClick={onAnalyze}><BookOpen size={15} />{paper.analysis_status === "ready" ? "重新分析" : "全文分析"}</Button></div>
    </article>
  );
}

function ScoreDetails({ paper }: { paper: IdeaScoutPaper }) {
  const labels: Record<string, string> = {
    overall_fit: "方向契合",
    theory_novelty: "理论新颖",
    transferable_value: "迁移价值",
    evidence_strength: "证据强度",
    implementation_feasibility: "实现可行性",
  };
  const entries = Object.entries(paper.scores || {}).filter(([, value]) => Number.isFinite(Number(value)));
  if (!entries.length && !paper.fulltext_rank_score) return null;
  return <section className="paper-score-details"><div><span className="section-kicker">Screening record</span>{paper.screening_basis ? <small>依据：{paper.screening_basis}</small> : null}</div><div>{entries.map(([key, value]) => <span key={key}><small>{labels[key] || key.replaceAll("_", " ")}</small><strong>{Number(value).toFixed(1)}</strong></span>)}{paper.fulltext_rank_score ? <span><small>全文复核得分</small><strong>{paper.fulltext_rank_score.toFixed(1)}</strong></span> : null}{paper.fulltext_score_delta ? <span><small>全文修正</small><strong>{paper.fulltext_score_delta > 0 ? "+" : ""}{paper.fulltext_score_delta.toFixed(1)}</strong></span> : null}</div></section>;
}

function FulltextReview({ paper }: { paper: IdeaScoutPaper }) {
  if (!paper.fulltext_review_status || paper.fulltext_review_status === "not_requested") return null;
  const labels: Record<string, string> = {
    evidence_for_score_change: "评分修正证据",
    experiment_support: "实验支持",
    method_findings: "方法与发现",
    limitations: "限制",
    direction_relevance: "方向关联",
  };
  const entries = Object.entries(paper.fulltext_review || {}).filter(([, value]) => value != null && String(value).trim());
  return <details className="paper-fulltext-review"><summary><span><BookOpen size={15} />全文复核记录</span><span>{paper.fulltext_review_status}</span></summary><div className="paper-review-meta">{paper.fulltext_review_source_type ? <span>来源 {paper.fulltext_review_source_type}</span> : null}{paper.fulltext_review_evidence_depth ? <span>证据深度 {paper.fulltext_review_evidence_depth}</span> : null}</div>{paper.fulltext_review_error ? <p className="paper-review-error">{paper.fulltext_review_error}</p> : null}<div className="paper-review-grid">{entries.map(([key, value]) => <section key={key}><strong>{labels[key] || key.replaceAll("_", " ")}</strong>{Array.isArray(value) ? <ul>{value.map((item) => <li key={String(item)}>{String(item)}</li>)}</ul> : <p>{typeof value === "object" ? JSON.stringify(value, null, 2) : String(value)}</p>}</section>)}</div></details>;
}

function ResearchFields({ fields }: { fields: Record<string, unknown> }) {
  const labels: Record<string, string> = { core_problem: "核心问题", core_insight: "核心洞见", method_mechanism: "方法机制", strongest_evidence: "最强证据", main_limitation: "主要限制", direction_relevance: "方向关联", research_questions: "可追问问题" };
  const entries = Object.entries(fields).filter(([key, value]) => labels[key] && value != null && String(value).trim());
  if (!entries.length) return null;
  return <section className="paper-research-fields"><span className="section-kicker">Research reading</span><div>{entries.map(([key, value]) => <article key={key}><strong>{labels[key]}</strong>{Array.isArray(value) ? <ul>{value.map((item) => <li key={String(item)}>{String(item)}</li>)}</ul> : <p>{String(value)}</p>}</article>)}</div></section>;
}

function JobCard({ job }: { job: IdeaScoutJob }) {
  const active = ACTIVE_JOB_STATUSES.has(job.status);
  return <details className={cn("scout-job-card", active && "active", job.status === "failed" && "failed")}><summary><span className="job-state-icon">{active ? <LoaderCircle className="spin" size={15} /> : job.status === "done" ? <Check size={15} /> : <CircleDot size={15} />}</span><span><strong>{job.kind === "paper_analysis" ? "全文分析" : "论文检索"}</strong><small>{job.created_at || job.job_id}</small></span><span className="job-status">{job.status}</span></summary>{job.error ? <p className="job-error">{job.error}</p> : null}{job.log_tail ? <pre>{job.log_tail}</pre> : <p>任务刚刚创建，等待第一条进度。</p>}</details>;
}

function numericPayload(values: AdvancedOptions): Record<string, number | undefined> {
  return Object.fromEntries(Object.entries(values).map(([key, value]) => [key, value.trim() ? Number(value) : undefined]));
}

async function seedFilePayload(file: File, maxMb: number) {
  if (file.size > maxMb * 1024 * 1024) throw new Error(`种子论文不能超过 ${maxMb} MB`);
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let index = 0; index < bytes.length; index += 0x8000) binary += String.fromCharCode(...bytes.subarray(index, index + 0x8000));
  return { name: file.name, content_type: file.type || "application/octet-stream", content_base64: window.btoa(binary) };
}

function preferredReport(paper: IdeaScoutPaperDetail): string {
  return paper.reports_markdown.paper_analysis_zh
    || paper.reports_markdown.deep_analysis_zh
    || paper.reports_markdown.paper_analysis_en
    || paper.reports_markdown.deep_analysis_en
    || "";
}
