import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Activity, ArrowLeft, Bot, BrainCircuit, Check, ChevronDown, CirclePause, CirclePlay, CircleStop, Clipboard, CloudMoon, Code2, CornerDownLeft, Database, FlaskConical, FolderGit2, Gauge, GitBranch, Layers3, LoaderCircle, MessageSquareText, MonitorCog, MoreHorizontal, Network, Plus, Radar, RefreshCw, ServerCog, Settings2, ShieldAlert, Sparkles, TestTube2, Trash2, X } from "lucide-react";
import { Button, EmptyState, ErrorState, LoadingState, StatusPill, Surface } from "../../components/ui";
import { useToast } from "../../context/ToastContext";
import { classicConsoleUrl, researchGateway } from "../../lib/client";
import { cn, compactId, normalizeResearchMessages } from "../../lib/format";
import type { ApprovalRequest, ChatMessage, OvernightPolicy, ResearchAction, ResearchProject, ResearchServer, ResearchWorkspace, ServerReadiness } from "../../lib/types";

const DEFAULT_POLICY: OvernightPolicy = {
  duration_hours: 8,
  max_iterations: 24,
  poll_interval_seconds: 60,
  max_actions_per_tick: 4,
  max_consecutive_failures: 5,
  max_no_progress_rounds: 6,
  auto_full_access: true,
  snapshot_each_round: true,
};

type ResearchTab = "conversation" | "plan" | "resources" | "artifacts";

export default function ResearchPage({ projectId, navigate }: { projectId?: string; navigate: (path: string) => void }) {
  const { showToast } = useToast();
  const [projects, setProjects] = useState<ResearchProject[]>([]);
  const [selectedId, setSelectedId] = useState(projectId || "");
  const [workspace, setWorkspace] = useState<ResearchWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<ResearchTab>("conversation");
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [operation, setOperation] = useState("");
  const [optimistic, setOptimistic] = useState<ChatMessage[]>([]);
  const [copied, setCopied] = useState("");
  const [projectDialog, setProjectDialog] = useState(false);
  const [settingsDialog, setSettingsDialog] = useState(false);
  const [serverDialog, setServerDialog] = useState(false);
  const streamRef = useRef<HTMLDivElement>(null);

  const loadProjects = useCallback(async () => {
    const list = await researchGateway.listProjects();
    setProjects(list);
    return list;
  }, []);

  const loadWorkspace = useCallback(async (id: string, quiet = false) => {
    if (!id) {
      setLoading(false);
      return;
    }
    if (quiet) setRefreshing(true);
    else setLoading(true);
    try {
      const next = await researchGateway.workspace(id);
      setWorkspace(next);
      setProjects(next.projects);
      setOptimistic([]);
      setError("");
      window.localStorage.setItem("clideck.researchProjectId", id);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    void loadProjects().then((list) => {
      if (!active) return;
      const stored = window.localStorage.getItem("clideck.researchProjectId") || "";
      const id = projectId || (list.some((item) => item.id === stored) ? stored : list[0]?.id || "");
      setSelectedId(id);
      if (id) {
        if (!projectId) navigate(`/research/${encodeURIComponent(id)}`);
        void loadWorkspace(id);
      } else {
        setLoading(false);
      }
    }).catch((reason) => {
      if (!active) return;
      setLoading(false);
      setError(reason instanceof Error ? reason.message : String(reason));
    });
    return () => { active = false; };
  }, [projectId]);

  useEffect(() => {
    if (!selectedId || !workspace) return;
    const activeManager = Boolean(workspace.manager?.active);
    const interval = activeManager ? 3_000 : 15_000;
    const id = window.setInterval(() => {
      if (!document.hidden) void loadWorkspace(selectedId, true);
    }, interval);
    return () => window.clearInterval(id);
  }, [selectedId, workspace?.manager?.active, loadWorkspace]);

  const detail = workspace?.detail;
  const currentProject = detail?.project || projects.find((item) => item.id === selectedId) || null;
  const permissionProfile = detail?.run?.permission_profile || "ask_before_dispatch";
  const messages = useMemo(() => [...normalizeResearchMessages((detail?.messages || []) as Array<Record<string, unknown>>), ...optimistic], [detail?.messages, optimistic]);

  useEffect(() => {
    const node = streamRef.current;
    if (node && messages.length) node.scrollTop = node.scrollHeight;
  }, [messages.length]);

  function selectProject(id: string) {
    setSelectedId(id);
    setWorkspace(null);
    navigate(`/research/${encodeURIComponent(id)}`);
  }

  async function sendMessage() {
    if (!currentProject || !message.trim()) return;
    const value = message.trim();
    setSending(true);
    setMessage("");
    setOptimistic([{ id: `research-user-${Date.now()}`, kind: "user", label: "你", text: value }, { id: `research-agent-${Date.now()}`, kind: "assistant", label: "ARIS", text: "正在理解目标并更新研究状态…" }]);
    try {
      await researchGateway.sendMessage(currentProject, detail?.run?.id, value, permissionProfile);
      await loadWorkspace(currentProject.id, true);
    } catch (reason) {
      setMessage(value);
      setOptimistic([]);
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSending(false);
    }
  }

  async function runOperation(name: string, action: () => Promise<unknown>, success: string) {
    setOperation(name);
    try {
      await action();
      showToast(success, "success");
      if (selectedId) await loadWorkspace(selectedId, true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setOperation("");
    }
  }

  async function copy(value: string, key: string) {
    await navigator.clipboard.writeText(value);
    setCopied(key);
    window.setTimeout(() => setCopied(""), 1_200);
  }

  if (loading && !workspace) return <div className="research-loading"><LoadingState label="正在进入科研工作台" /></div>;

  return (
    <div className="research-app">
      <header className="research-appbar">
        <button className="research-exit" type="button" aria-label="退出科研" onClick={() => navigate("/")}><ArrowLeft size={17} /><span>退出科研</span></button>
        <div className="research-brand"><span className="research-emblem"><FlaskConical size={20} /></span><div><strong>CliDeck Research</strong><small>扩展工作台</small></div></div>
        <div className="research-project-switcher">
          <span>当前项目</span>
          <label><select value={selectedId} onChange={(event) => selectProject(event.target.value)}><option value="">选择研究项目</option>{projects.map((project) => <option value={project.id} key={project.id}>{project.title}</option>)}</select><ChevronDown size={15} /></label>
          <button className="icon-button research-new-project" type="button" aria-label="新建研究项目" onClick={() => setProjectDialog(true)}><Plus size={17} /></button>
        </div>
        <div className="research-app-actions"><span className={cn("manager-signal", workspace?.manager?.active && "active")}><span />{workspace?.manager?.status || "未连接"}</span><button className="icon-button dark" type="button" aria-label="打开论文雷达" onClick={() => navigate("/idea-scout")}><Radar size={17} /></button><button className="icon-button dark" type="button" aria-label="刷新科研状态" onClick={() => selectedId && void loadWorkspace(selectedId, true)}><RefreshCw className={refreshing ? "spin" : ""} size={17} /></button><button className="icon-button dark" type="button" aria-label="科研设置" onClick={() => setSettingsDialog(true)}><Settings2 size={17} /></button></div>
      </header>

      {error && !workspace ? <div className="research-error-wrap"><ErrorState title="无法载入科研项目" message={error} onRetry={() => selectedId && void loadWorkspace(selectedId)} /></div> : null}
      {!loading && !workspace && !error ? <div className="research-empty"><EmptyState icon={<TestTube2 size={30} />} title="从一个本地项目开始" detail="科研工作台会把目标、代码、数据、服务器和 ARIS 循环组织在同一个项目里。" action={<Button variant="primary" onClick={() => setProjectDialog(true)}><Plus size={16} />创建研究项目</Button>} /></div> : null}

      {workspace && detail && currentProject ? (
        <div className="research-layout">
          <aside className="research-project-rail">
            <div className="project-rail-head"><span className="section-kicker">Project field</span><h1>{currentProject.title}</h1><p>{detail.workspace?.local_root || "尚未关联本地工作区"}</p></div>
            <ResearchPhaseSpine workspace={workspace} />
            <div className="project-rail-meta"><div><span>运行</span><strong>{detail.run?.status || "未开始"}</strong></div><div><span>权限</span><strong>{permissionProfile.replaceAll("_", " ")}</strong></div><div><span>分片</span><strong>{detail.shards.length}</strong></div></div>
            <div className="project-rail-actions"><Button variant="secondary" busy={operation === "monitor"} onClick={() => void runOperation("monitor", () => researchGateway.monitor(currentProject.id), "研究状态已刷新")}><Activity size={15} />收集状态</Button><a href={`${classicConsoleUrl()}#research`}><MonitorCog size={15} />高级经典控制</a></div>
          </aside>

          <main className="research-center">
            <nav className="research-tabs" aria-label="科研工作区视图">
              <button className={tab === "conversation" ? "active" : ""} type="button" onClick={() => setTab("conversation")}><MessageSquareText size={16} />对话</button>
              <button className={tab === "plan" ? "active" : ""} type="button" onClick={() => setTab("plan")}><Layers3 size={16} />计划</button>
              <button className={tab === "resources" ? "active" : ""} type="button" onClick={() => setTab("resources")}><Network size={16} />资源</button>
              <button className={tab === "artifacts" ? "active" : ""} type="button" onClick={() => setTab("artifacts")}><FolderGit2 size={16} />产物</button>
            </nav>

            {tab === "conversation" ? (
              <div className="research-conversation">
                <div className="research-stream" ref={streamRef}>
                  <div className="research-thread-intro"><span className="aris-avatar"><BrainCircuit size={20} /></span><div><strong>ARIS 研究控制器</strong><p>{currentProject.intent?.direction || "描述你想推进的研究方向，控制器会更新计划、资源绑定与下一步动作。"}</p></div></div>
                  {messages.length ? messages.map((item) => <ResearchMessage key={item.id} message={item} copied={copied === item.id} onCopy={() => void copy(item.text, item.id)} />) : <EmptyState icon={<Sparkles size={25} />} title="项目上下文已经就绪" detail="先说明目前做到了哪里，或直接告诉 ARIS 下一步目标。" />}
                </div>
                <div className="research-composer">
                  <textarea value={message} disabled={sending} onChange={(event) => setMessage(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void sendMessage(); } }} placeholder="告诉 ARIS 接下来要研究、验证或整理什么…" />
                  <div className="research-composer-foot"><span><Bot size={14} />{workspace.manager?.model || "默认控制器"} · {workspace.manager?.effort || "默认推理"}</span><Button variant="primary" busy={sending} disabled={!message.trim()} onClick={() => void sendMessage()}>发送<CornerDownLeft size={16} /></Button></div>
                </div>
              </div>
            ) : null}

            {tab === "plan" ? <PlanView workspace={workspace} onConfirm={(action) => void runOperation(`action-${action.id}`, () => researchGateway.confirmAction(currentProject.id, action.id, permissionProfile), "动作已确认")} operation={operation} /> : null}
            {tab === "resources" ? <ResourceView workspace={workspace} onAddServer={() => setServerDialog(true)} onInspect={(serverId) => void runOperation(`inspect-${serverId}`, () => researchGateway.inspectServer(currentProject.id, serverId), "服务器检查完成")} onPrepare={(serverId) => void runOperation(`prepare-${serverId}`, () => researchGateway.prepareServer(currentProject.id, serverId), "准备任务已创建")} operation={operation} /> : null}
            {tab === "artifacts" ? <ArtifactView workspace={workspace} /> : null}
          </main>

          <aside className="research-state-rail">
            <ManagerPanel workspace={workspace} project={currentProject} operation={operation} runOperation={runOperation} onSettings={() => setSettingsDialog(true)} />
            <ApprovalPanel approvals={workspace.approvals} operation={operation} onResolve={(approval, decision) => void runOperation(`approval-${approval.id}`, () => researchGateway.resolveApproval(currentProject.id, approval.id, decision), "审批决定已发送")} />
            <OvernightPanel workspace={workspace} operation={operation} onAction={(action) => void runOperation(`overnight-${action}`, () => researchGateway.overnightAction(currentProject.id, action, workspace.overnight?.policy || DEFAULT_POLICY), `夜间任务已${action === "start" ? "启动" : action === "pause" ? "暂停" : action === "resume" ? "继续" : "停止"}`)} />
            <NextActions actions={detail.next_actions} />
          </aside>
        </div>
      ) : null}

      {projectDialog ? <ProjectDialog onClose={() => setProjectDialog(false)} onCreated={(project) => { setProjectDialog(false); setProjects((items) => [...items.filter((item) => item.id !== project.id), project]); selectProject(project.id); }} /> : null}
      {settingsDialog && currentProject && workspace ? <ManagerSettingsDialog project={currentProject} workspace={workspace} onClose={() => setSettingsDialog(false)} onSaved={async () => { setSettingsDialog(false); await loadWorkspace(currentProject.id, true); }} /> : null}
      {serverDialog ? <ResearchServerDialog onClose={() => setServerDialog(false)} onSaved={async () => { setServerDialog(false); if (selectedId) await loadWorkspace(selectedId, true); }} /> : null}
    </div>
  );
}

function ResearchPhaseSpine({ workspace }: { workspace: ResearchWorkspace }) {
  const loop = workspace.detail.memory?.loop_status as Record<string, unknown> | undefined;
  const workflow = workspace.detail.memory?.aris_workflow as Record<string, unknown> | undefined;
  const current = String(workflow?.current_phase || loop?.phase || workspace.detail.shards.find((item) => item.status === "running")?.phase || workspace.detail.shards.at(-1)?.phase || "framing");
  const phases = [
    ["framing", "问题与假设"],
    ["idea", "方案探索"],
    ["experiment", "实验与采集"],
    ["analyze", "结果分析"],
    ["claim", "结论与写作"],
  ];
  const activeIndex = Math.max(0, phases.findIndex(([key]) => current.toLowerCase().includes(key)));
  return <ol className="phase-spine">{phases.map(([key, label], index) => <li className={cn(index < activeIndex && "done", index === activeIndex && "active")} key={key}><span>{index < activeIndex ? <Check size={13} /> : index + 1}</span><div><strong>{label}</strong>{index === activeIndex ? <small>{current.replaceAll("_", " ")}</small> : null}</div></li>)}</ol>;
}

function ResearchMessage({ message, copied, onCopy }: { message: ChatMessage; copied: boolean; onCopy: () => void }) {
  return <article className={cn("research-message", `research-message-${message.kind}`)}><header><span>{message.label}</span>{message.createdAt ? <time>{new Date(message.createdAt).toLocaleString()}</time> : null}<button type="button" aria-label="复制消息" onClick={onCopy}>{copied ? <Check size={14} /> : <Clipboard size={14} />}</button></header><div className="markdown-body"><ReactMarkdown remarkPlugins={[remarkGfm]}>{message.text}</ReactMarkdown></div>{message.text.includes("正在理解目标") ? <span className="thinking-line"><LoaderCircle className="spin" size={14} />控制器正在工作</span> : null}</article>;
}

function PlanView({ workspace, onConfirm, operation }: { workspace: ResearchWorkspace; onConfirm: (action: ResearchAction) => void; operation: string }) {
  const { detail } = workspace;
  return <div className="research-tab-panel"><div className="tab-panel-head"><div><span className="section-kicker">Execution map</span><h2>研究计划与分片</h2></div><StatusPill status={detail.run?.status || "draft"} /></div>{detail.pending_actions.length ? <section className="pending-action-band"><ShieldAlert size={18} /><div><strong>{detail.pending_actions.length} 个动作需要确认</strong><p>确认后才会执行受权限策略保护的操作。</p></div></section> : null}<div className="shard-grid">{detail.shards.length ? detail.shards.map((shard) => <article className="shard-card" key={shard.id}><div className="shard-head"><StatusPill status={shard.status} /><span>{shard.phase.replaceAll("_", " ")}</span></div><h3>{shard.title}</h3><dl><div><dt>服务器</dt><dd>{shard.server_id || "待调度"}</dd></div><div><dt>产物</dt><dd>{shard.artifact_status || "未采集"}</dd></div></dl>{shard.last_error ? <p className="shard-error">{shard.last_error}</p> : null}</article>) : <EmptyState icon={<Layers3 size={24} />} title="还没有研究分片" detail="在对话中确定目标后，计划会在这里展开。" />}</div>{detail.pending_actions.length ? <section className="action-queue"><div className="surface-heading"><div><span className="section-kicker">Confirmation queue</span><h2>待确认动作</h2></div></div>{detail.pending_actions.map((action) => <article className="action-row" key={action.id}><span className={`risk risk-${action.risk || "low"}`}>{action.risk || "low"}</span><div><strong>{action.title}</strong><p>{action.reason || action.action}</p></div><Button variant="primary" busy={operation === `action-${action.id}`} onClick={() => onConfirm(action)}>确认</Button></article>)}</section> : null}</div>;
}

function ResourceView({ workspace, onAddServer, onInspect, onPrepare, operation }: { workspace: ResearchWorkspace; onAddServer: () => void; onInspect: (serverId: string) => void; onPrepare: (serverId: string) => void; operation: string }) {
  const readinessMap = new Map(workspace.detail.readiness.map((item) => [item.server_id, item]));
  const snapshotMap = new Map(workspace.detail.resource_snapshots.map((item) => [item.server_id, item]));
  return <div className="research-tab-panel"><div className="tab-panel-head"><div><span className="section-kicker">Research infrastructure</span><h2>研究资源</h2></div><Button variant="primary" onClick={onAddServer}><Plus size={16} />添加服务器</Button></div><div className="resource-server-list">{workspace.servers.length ? workspace.servers.map((server) => { const ready = readinessMap.get(server.id); const snapshot = snapshotMap.get(server.id); return <article className="resource-server" key={server.id}><div className="resource-server-icon"><ServerCog size={21} /></div><div className="resource-server-main"><div><h3>{server.label}</h3><StatusPill status={ready?.status || snapshot?.probe_status || "unknown"} /></div><code>{server.ssh} · {server.remote_cwd}</code><div className="resource-facts"><span><Gauge size={14} />{snapshot?.online ? "在线" : "未探测"}</span><span><Database size={14} />{snapshot?.disk_free_gb != null ? `${snapshot.disk_free_gb} GB 可用` : "磁盘未知"}</span><span><Code2 size={14} />{ready?.code_status || "code unknown"}</span></div>{snapshot?.gpus?.length ? <div className="gpu-strip">{snapshot.gpus.map((gpu, index) => <span key={index}><strong>{gpu.name || `GPU ${index}`}</strong><small>{gpu.memory_free_mb != null && gpu.memory_total_mb ? `${Math.round(gpu.memory_free_mb / 1024)} / ${Math.round(gpu.memory_total_mb / 1024)} GB` : "显存未知"}</small></span>)}</div> : null}{ready?.last_error || snapshot?.error ? <p className="resource-error">{ready?.last_error || snapshot?.error}</p> : null}</div><div className="resource-server-actions"><Button variant="ghost" busy={operation === `inspect-${server.id}`} onClick={() => onInspect(server.id)}>检查</Button><Button variant="secondary" busy={operation === `prepare-${server.id}`} onClick={() => onPrepare(server.id)}>准备</Button></div></article>; }) : <EmptyState icon={<Network size={25} />} title="没有研究服务器" detail="添加一台服务器后，代码、数据和环境就绪度会出现在这里。" action={<Button variant="primary" onClick={onAddServer}><Plus size={16} />添加服务器</Button>} />}</div></div>;
}

function ArtifactView({ workspace }: { workspace: ResearchWorkspace }) {
  const { detail } = workspace;
  return <div className="research-tab-panel"><div className="tab-panel-head"><div><span className="section-kicker">Project materials</span><h2>代码、数据与产物</h2></div></div><div className="artifact-grid"><Surface className="artifact-card"><FolderGit2 size={20} /><span className="section-kicker">Workspace</span><h3>{detail.workspace?.local_root || "未配置"}</h3>{detail.workspace ? <dl><div><dt>分支</dt><dd>{detail.workspace.git_branch || "—"}</dd></div><div><dt>提交</dt><dd>{compactId(detail.workspace.git_commit, 8)}</dd></div><div><dt>状态</dt><dd>{detail.workspace.dirty ? "有未提交改动" : "干净"}</dd></div></dl> : <p>创建项目时选择本地目录。</p>}</Surface><Surface className="artifact-card"><Code2 size={20} /><span className="section-kicker">Code snapshot</span><h3>{detail.code_snapshot ? String(detail.code_snapshot.source_kind || "代码快照") : "尚无快照"}</h3><p>{detail.code_snapshot ? String(detail.code_snapshot.commit || detail.code_snapshot.archive_path || "已记录") : "计划执行前可在经典高级控制中创建快照。"}</p></Surface><Surface className="artifact-card span-2"><Database size={20} /><span className="section-kicker">Datasets</span><h3>{detail.dataset_plans?.length || 0} 个数据计划</h3>{detail.dataset_plans?.length ? <div className="dataset-list">{detail.dataset_plans.map((plan, index) => <article key={String(plan.id || index)}><strong>{String(plan.label || plan.id || "Dataset")}</strong><code>{String(plan.target_path || "")}</code><StatusPill status={String(plan.source_type || "planned")} /></article>)}</div> : <p>尚未为这个项目声明数据集。</p>}</Surface></div></div>;
}

function ManagerPanel({ workspace, project, operation, runOperation, onSettings }: { workspace: ResearchWorkspace; project: ResearchProject; operation: string; runOperation: (name: string, action: () => Promise<unknown>, success: string) => Promise<void>; onSettings: () => void }) {
  const manager = workspace.manager;
  return <section className="state-block manager-block"><div className="state-block-head"><div><span className="section-kicker">ARIS manager</span><h2>控制器</h2></div><button className="icon-button subtle" type="button" aria-label="控制器设置" onClick={onSettings}><Settings2 size={15} /></button></div><div className="manager-presence"><span className={cn("manager-orb", manager?.active && "active")}><BrainCircuit size={21} /></span><div><StatusPill status={manager?.status || "offline"} /><strong>{manager?.model || "默认模型"}</strong><small>{manager?.effort || "默认推理强度"}</small></div></div><div className="manager-actions">{manager?.status === "pending_reconcile" ? <Button variant="primary" busy={operation === "reconcile"} onClick={() => void runOperation("reconcile", () => researchGateway.reconcile(project.id), "控制器输出已合并")}>合并输出</Button> : null}{manager?.active ? <Button variant="danger" busy={operation === "interrupt"} onClick={() => void runOperation("interrupt", () => researchGateway.interrupt(project.id), "控制器已中断")}><CircleStop size={14} />停止</Button> : null}{!manager?.active && manager?.status !== "pending_reconcile" ? <span className="manager-ready"><Check size={14} />可以接收新目标</span> : null}</div></section>;
}

function ApprovalPanel({ approvals, operation, onResolve }: { approvals: ApprovalRequest[]; operation: string; onResolve: (approval: ApprovalRequest, decision: string) => void }) {
  if (!approvals.length) return null;
  return <section className="state-block approval-block"><div className="state-block-head"><div><span className="section-kicker">Approvals</span><h2>等待审批 <span>{approvals.length}</span></h2></div></div>{approvals.map((approval) => <article className="research-approval" key={approval.id}><ShieldAlert size={17} /><div><strong>{approval.title || approval.method || "控制器请求操作"}</strong><p>{approval.reason || JSON.stringify(approval.params || {})}</p><div><Button variant="ghost" busy={operation === `approval-${approval.id}`} onClick={() => onResolve(approval, "decline")}>拒绝</Button><Button variant="primary" busy={operation === `approval-${approval.id}`} onClick={() => onResolve(approval, "accept")}>允许</Button></div></div></article>)}</section>;
}

function OvernightPanel({ workspace, operation, onAction }: { workspace: ResearchWorkspace; operation: string; onAction: (action: "start" | "pause" | "resume" | "stop") => void }) {
  const session = workspace.overnight?.session;
  return <section className="state-block overnight-block"><div className="state-block-head"><div><span className="section-kicker">Overnight</span><h2>夜间任务</h2></div><CloudMoon size={18} /></div>{session ? <><div className="overnight-progress"><div><StatusPill status={session.status} /><span>{session.iteration} / {session.policy.max_iterations} 轮</span></div><progress value={session.iteration} max={session.policy.max_iterations} /><p>{session.last_action || session.stop_reason || "等待下一轮"}</p></div><div className="overnight-actions">{session.status === "running" ? <Button variant="secondary" busy={operation === "overnight-pause"} onClick={() => onAction("pause")}><CirclePause size={14} />暂停</Button> : session.status === "paused" ? <Button variant="primary" busy={operation === "overnight-resume"} onClick={() => onAction("resume")}><CirclePlay size={14} />继续</Button> : null}{["running", "paused"].includes(session.status) ? <Button variant="ghost" busy={operation === "overnight-stop"} onClick={() => onAction("stop")}><CircleStop size={14} />停止</Button> : null}</div></> : <><p className="state-description">按预算自主推进项目，只在需要确认或遇到阻塞时停下。</p><Button variant="secondary" disabled={!workspace.detail.run} busy={operation === "overnight-start"} onClick={() => onAction("start")}><CloudMoon size={15} />启动夜间任务</Button></>}</section>;
}

function NextActions({ actions }: { actions: Array<Record<string, unknown>> }) {
  return <section className="state-block next-block"><div className="state-block-head"><div><span className="section-kicker">Next</span><h2>下一步</h2></div></div>{actions.length ? <ol className="next-action-list">{actions.slice(0, 5).map((action, index) => <li key={String(action.id || index)}><span>{index + 1}</span><div><strong>{String(action.title || action.action || "下一步")}</strong><p>{String(action.reason || action.description || "")}</p></div></li>)}</ol> : <p className="state-description">继续对话或收集状态后，建议动作会出现在这里。</p>}</section>;
}

function ProjectDialog({ onClose, onCreated }: { onClose: () => void; onCreated: (project: ResearchProject) => void }) {
  const { showToast } = useToast();
  const [title, setTitle] = useState("");
  const [root, setRoot] = useState("");
  const [saving, setSaving] = useState(false);
  async function submit(event: FormEvent) { event.preventDefault(); setSaving(true); try { const result = await researchGateway.createProject(title, root); onCreated(result.project); } catch (reason) { showToast(reason instanceof Error ? reason.message : String(reason), "error"); } finally { setSaving(false); } }
  return <div className="dialog-backdrop research-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><form className="dialog-panel project-dialog" onSubmit={(event) => void submit(event)}><div className="dialog-head"><div><span className="section-kicker">New research field</span><h2>创建研究项目</h2></div><button className="icon-button" type="button" aria-label="关闭" onClick={onClose}><X size={18} /></button></div><p>选择一个已经存在的本地项目目录。CliDeck 会读取 Git 状态并建立独立研究上下文。</p><label><span>项目名称</span><input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="主动式 AI 助手" /></label><label><span>本地项目目录</span><input required value={root} onChange={(event) => setRoot(event.target.value)} placeholder="D:\research\my-project" /></label><div className="dialog-actions"><Button variant="ghost" type="button" onClick={onClose}>取消</Button><Button variant="primary" type="submit" busy={saving}><Plus size={16} />创建项目</Button></div></form></div>;
}

function ManagerSettingsDialog({ project, workspace, onClose, onSaved }: { project: ResearchProject; workspace: ResearchWorkspace; onClose: () => void; onSaved: () => void }) {
  const { showToast } = useToast();
  const [model, setModel] = useState(workspace.manager?.model || project.aris_manager_model || "");
  const [effort, setEffort] = useState(workspace.manager?.effort || project.aris_manager_effort || "");
  const [access, setAccess] = useState(project.aris_manager_access_mode || "workspace_write");
  const [approval, setApproval] = useState(project.aris_manager_approval_policy || "on_request");
  const [saving, setSaving] = useState(false);
  async function submit(event: FormEvent) { event.preventDefault(); const privileged = access === "full_access" || approval === "never"; if (privileged && !window.confirm("这会允许控制器获得更高权限。确认保存吗？")) return; setSaving(true); try { await researchGateway.saveManagerSettings(project.id, { model, effort, access_mode: access, approval_policy: approval, confirm_privileged: privileged }); showToast("控制器设置已保存", "success"); onSaved(); } catch (reason) { showToast(reason instanceof Error ? reason.message : String(reason), "error"); } finally { setSaving(false); } }
  return <div className="dialog-backdrop research-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><form className="dialog-panel settings-dialog" onSubmit={(event) => void submit(event)}><div className="dialog-head"><div><span className="section-kicker">ARIS manager</span><h2>控制器设置</h2></div><button className="icon-button" type="button" aria-label="关闭" onClick={onClose}><X size={18} /></button></div><div className="form-grid"><label><span>模型</span><input value={model} onChange={(event) => setModel(event.target.value)} placeholder="使用系统默认模型" /></label><label><span>推理强度</span><select value={effort} onChange={(event) => setEffort(event.target.value)}><option value="">模型默认</option><option value="low">low</option><option value="medium">medium</option><option value="high">high</option><option value="xhigh">xhigh</option></select></label><label><span>文件访问</span><select value={access} onChange={(event) => setAccess(event.target.value)}><option value="read_only">只读</option><option value="workspace_write">工作区写入</option><option value="full_access">完整访问</option></select></label><label><span>审批策略</span><select value={approval} onChange={(event) => setApproval(event.target.value)}><option value="untrusted">不可信操作</option><option value="on_request">按请求审批</option><option value="never">从不询问</option></select></label></div><div className="dialog-actions"><Button variant="ghost" type="button" onClick={onClose}>取消</Button><Button variant="primary" type="submit" busy={saving}>保存设置</Button></div></form></div>;
}

function ResearchServerDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const { showToast } = useToast();
  const [form, setForm] = useState({ id: "", label: "", ssh: "", password: "", remote_cwd: "~", tags: "", max_concurrent_shards: 1, permission_ceiling: "auto_safe_tasks", enabled: true });
  const [saving, setSaving] = useState(false);
  async function submit(event: FormEvent) { event.preventDefault(); setSaving(true); try { await researchGateway.saveServer({ ...form, tags: form.tags.split(",").map((item) => item.trim()).filter(Boolean), permission_inherits_project: true, allow_full_access_codex: false }); showToast("研究服务器已保存", "success"); onSaved(); } catch (reason) { showToast(reason instanceof Error ? reason.message : String(reason), "error"); } finally { setSaving(false); } }
  return <div className="dialog-backdrop research-dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}><form className="dialog-panel server-dialog" onSubmit={(event) => void submit(event)}><div className="dialog-head"><div><span className="section-kicker">Research server</span><h2>添加研究服务器</h2></div><button className="icon-button" type="button" aria-label="关闭" onClick={onClose}><X size={18} /></button></div><div className="form-grid"><label><span>ID</span><input required value={form.id} onChange={(event) => setForm({ ...form, id: event.target.value })} placeholder="gpu-a" /></label><label><span>名称</span><input required value={form.label} onChange={(event) => setForm({ ...form, label: event.target.value })} placeholder="GPU A" /></label><label className="span-2"><span>SSH 地址</span><input required value={form.ssh} onChange={(event) => setForm({ ...form, ssh: event.target.value })} placeholder="root@host:22" /></label><label><span>远程目录</span><input value={form.remote_cwd} onChange={(event) => setForm({ ...form, remote_cwd: event.target.value })} /></label><label><span>密码（可选）</span><input type="password" value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></label><label><span>标签</span><input value={form.tags} onChange={(event) => setForm({ ...form, tags: event.target.value })} placeholder="4090, experiment" /></label><label><span>并发分片</span><input type="number" min="1" value={form.max_concurrent_shards} onChange={(event) => setForm({ ...form, max_concurrent_shards: Number(event.target.value) })} /></label></div><div className="dialog-actions"><Button variant="ghost" type="button" onClick={onClose}>取消</Button><Button variant="primary" type="submit" busy={saving}>保存服务器</Button></div></form></div>;
}
