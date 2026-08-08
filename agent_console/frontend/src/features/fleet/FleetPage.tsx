import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, ArrowUpRight, Bot, Check, ChevronRight, CircleDot, Clipboard, Command, Search, ServerCrash, Sparkles } from "lucide-react";
import { useFleet } from "../../context/FleetContext";
import { useToast } from "../../context/ToastContext";
import { fleetGateway } from "../../lib/client";
import { activityText, cn, compactId, formatAge, sessionTitle } from "../../lib/format";
import type { HostSession, HostSnapshot } from "../../lib/types";
import { Button, EmptyState, ErrorState, LoadingState, Metric, StatusPill, Surface } from "../../components/ui";
import { inferRemoteCwd, remotePathSuggestions } from "./launch";
import { assignHostTones, RECENT_ACTIVITY_DAYS, recentStatusCounts } from "./stats";

interface SessionRow {
  host: HostSnapshot;
  session: HostSession;
}

interface AttentionItem {
  id: string;
  tone: "error" | "waiting";
  title: string;
  detail: string;
  label: string;
  key?: string;
}

const STATUS_ORDER = ["running", "waiting", "idle", "stale", "completed"];
const STATUS_LABELS: Record<string, string> = {
  running: "运行",
  waiting: "等待",
  idle: "空闲",
  stale: "过期",
  completed: "完成",
};

export function FleetPage({ navigate }: { navigate: (path: string) => void }) {
  const { workspace, loading, error, refresh } = useFleet();
  const { showToast } = useToast();
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("");
  const [launchOpen, setLaunchOpen] = useState(false);
  const [launchHost, setLaunchHost] = useState("");
  const [launchCwd, setLaunchCwd] = useState("");
  const [launchCwdEdited, setLaunchCwdEdited] = useState(false);
  const [launchScreen, setLaunchScreen] = useState("");
  const [starting, setStarting] = useState(false);
  const [copiedKey, setCopiedKey] = useState("");

  const allRows = useMemo<SessionRow[]>(() => workspace?.hosts.flatMap((host) => host.sessions.map((session) => ({ host, session }))) || [], [workspace]);

  const rows = useMemo<SessionRow[]>(() => {
    const needle = query.trim().toLowerCase();
    return allRows
      .filter(({ host, session }) => {
        if (status && session.status !== status) return false;
        if (!needle) return true;
        return [host.host_id, host.host_label, session.project_name, session.cwd, session.last_prompt, session.last_response, session.model, session.platform, session.session_id]
          .filter(Boolean).join(" ").toLowerCase().includes(needle);
      })
      .sort((a, b) => (b.session.transcript_mtime_ms || b.host.collected_at_ms || 0) - (a.session.transcript_mtime_ms || a.host.collected_at_ms || 0));
  }, [allRows, query, status]);

  const recentCounts = useMemo(() => recentStatusCounts(workspace?.hosts || []), [workspace]);
  const hostTones = useMemo(
    () => assignHostTones(workspace?.hosts.map((host) => host.host_id) || []),
    [workspace],
  );

  const attention = useMemo<AttentionItem[]>(() => {
    if (!workspace) return [];
    const issues: AttentionItem[] = workspace.hosts.flatMap((host) => host.errors.map((item) => ({
      id: `${host.host_id}-${item.kind}`,
      tone: "error",
      title: host.host_label || host.host_id,
      detail: item.message,
      label: item.kind,
    })));
    const waiting: AttentionItem[] = rows.filter(({ session }) => session.status === "waiting").slice(0, 5).map(({ host, session }) => ({
      id: session.key,
      tone: "waiting",
      title: sessionTitle(session),
      detail: activityText(session),
      label: `${host.host_label} · waiting`,
      key: session.key,
    }));
    return [...issues, ...waiting].slice(0, 8);
  }, [workspace, rows]);

  const remoteHosts = workspace?.hosts.filter((host) => host.host_id !== "local") || [];
  const selectedLaunchHost = launchHost || remoteHosts[0]?.host_id || "";
  const selectedLaunchSnapshot = remoteHosts.find((host) => host.host_id === selectedLaunchHost) || null;
  const selectedLaunchConfig = workspace?.configuredHosts.find((host) => host.id === selectedLaunchHost) || null;
  const launchCwdOptions = useMemo(
    () => remotePathSuggestions(selectedLaunchSnapshot, selectedLaunchConfig),
    [selectedLaunchSnapshot, selectedLaunchConfig],
  );
  const inferredLaunchCwd = useMemo(
    () => inferRemoteCwd(selectedLaunchSnapshot, selectedLaunchConfig),
    [selectedLaunchSnapshot, selectedLaunchConfig],
  );

  useEffect(() => {
    if (launchOpen && !launchCwdEdited) setLaunchCwd(inferredLaunchCwd);
  }, [launchOpen, launchCwdEdited, inferredLaunchCwd]);

  function toggleLaunchPanel() {
    if (!launchOpen) {
      setLaunchCwdEdited(false);
      setLaunchCwd(inferredLaunchCwd);
    }
    setLaunchOpen((value) => !value);
  }

  function selectLaunchHost(hostId: string) {
    const host = remoteHosts.find((item) => item.host_id === hostId) || null;
    const config = workspace?.configuredHosts.find((item) => item.id === hostId) || null;
    setLaunchHost(hostId);
    setLaunchCwd(inferRemoteCwd(host, config));
    setLaunchCwdEdited(false);
  }

  async function startSession() {
    if (!selectedLaunchHost) return;
    setStarting(true);
    try {
      await fleetGateway.startSession(selectedLaunchHost, launchCwd, launchScreen);
      showToast("远程 Codex 会话已启动", "success");
      setLaunchOpen(false);
      setLaunchScreen("");
      await refresh(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setStarting(false);
    }
  }

  async function copyResume(session: HostSession) {
    if (!session.resume_command) return;
    await navigator.clipboard.writeText(session.resume_command);
    setCopiedKey(session.key);
    window.setTimeout(() => setCopiedKey(""), 1_500);
  }

  if (loading && !workspace) return <LoadingState label="正在收集本地与远程会话" />;
  if (error && !workspace) return <ErrorState message={error} onRetry={() => void refresh(true)} />;
  if (!workspace) return null;

  return (
    <div className="console-workspace fleet-workspace">
      <div className="workspace-primary">
        <section className="console-intro">
          <div>
            <span className="section-kicker"><CircleDot size={14} />Live snapshot</span>
            <h1>运行中的工作，一眼看清。</h1>
            <p>控制台只展示会话和主机信号；科研项目不会在这里产生噪声。</p>
          </div>
          <Button variant="primary" onClick={toggleLaunchPanel}><Command size={17} />{launchOpen ? "收起新建" : "新建 Codex"}</Button>
        </section>

        <section className="status-runway" aria-label="会话状态总览">
          <div className="runway-head">
            <span>近 {RECENT_ACTIVITY_DAYS} 天活动</span>
            <strong>{recentCounts.total || 0} 个近期会话</strong>
          </div>
          <div className="runway-track" aria-hidden="true">
            {STATUS_ORDER.map((name) => <span className={`runway-${name}`} key={name} style={{ flexGrow: Math.max(1, recentCounts[name] || 0) }} />)}
          </div>
          <div className="runway-metrics">
            <Metric tone="live" label="运行" value={recentCounts.running || 0} />
            <Metric tone="waiting" label="等待" value={recentCounts.waiting || 0} />
            <Metric tone="idle" label="空闲" value={recentCounts.idle || 0} />
            <Metric tone="stale" label="过期" value={recentCounts.stale || 0} />
            <Metric tone="neutral" label="已完成" value={recentCounts.completed || 0} />
          </div>
        </section>

        {launchOpen ? (
          <Surface className="launch-panel" aria-label="新建远程 Codex 会话">
            <div className="surface-heading">
              <div><span className="section-kicker"><Sparkles size={14} />Quick launch</span><h2>在远程主机开启一个工作面</h2></div>
              <span className="surface-note">使用现有 SSH 主机配置</span>
            </div>
            <div className="launch-grid">
              <label><span>主机</span><select value={selectedLaunchHost} onChange={(event) => selectLaunchHost(event.target.value)}>{remoteHosts.map((host) => <option key={host.host_id} value={host.host_id}>{host.host_label}</option>)}</select></label>
              <label><span>工作目录</span><input list="launch-cwd-options" value={launchCwd} onChange={(event) => { setLaunchCwd(event.target.value); setLaunchCwdEdited(true); }} placeholder="选择或输入远程工作目录" /><datalist id="launch-cwd-options">{launchCwdOptions.map((path) => <option value={path} key={path} />)}</datalist></label>
              <label><span>Screen 名称（可选）</span><input value={launchScreen} onChange={(event) => setLaunchScreen(event.target.value)} placeholder="experiment-a" /></label>
              <Button variant="primary" busy={starting} disabled={!selectedLaunchHost} onClick={() => void startSession()}>启动会话<ArrowUpRight size={16} /></Button>
            </div>
          </Surface>
        ) : null}

        <section className="session-index">
          <div className="index-toolbar">
            <div className="index-title"><span className="section-kicker">Session index</span><h2>会话</h2><span className="result-count">{rows.length}</span></div>
            <div className="filters">
              <label className="search-field"><Search size={16} /><span className="sr-only">搜索会话</span><input type="search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="搜索项目、主机、路径或提示词" /></label>
              <label><span className="sr-only">状态</span><select value={status} onChange={(event) => setStatus(event.target.value)}><option value="">全部状态</option>{STATUS_ORDER.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
            </div>
          </div>
          {error ? <div className="inline-warning"><AlertTriangle size={15} />后台刷新失败：{error}</div> : null}
          {rows.length ? (
            <div className="session-list" role="list">
              {rows.map(({ host, session }) => (
                <article className={cn("session-row", `session-row-${session.status.toLowerCase().replaceAll("_", "-")}`, `host-tone-${hostTones[host.host_id] ?? 0}`)} key={session.key} role="listitem">
                  <div className="session-spine"><span className={`spine-node node-${session.status}`} /><span className="spine-line" /></div>
                  <div className="session-state"><StatusPill status={session.status}>{STATUS_LABELS[session.status] || session.status}</StatusPill><small>{session.confidence || "unknown"}</small></div>
                  <div className="session-identity">
                    <button type="button" onClick={() => navigate(`/sessions/${encodeURIComponent(session.key)}`)}>
                      <strong>{sessionTitle(session)}</strong>
                      <span className="session-origin"><span className="host-badge"><span className="host-dot" aria-hidden="true" />{host.host_label}</span><span>{session.platform}/{session.source}</span></span>
                    </button>
                  </div>
                  <div className="session-activity"><strong>{activityText(session)}</strong><span>{session.cwd || session.transcript_path || "没有路径信息"}</span></div>
                  <div className="session-meta"><span>{session.model || "默认模型"}</span><code title={session.session_id || session.key}>{compactId(session.session_id || session.key)}</code><small>{formatAge(session.transcript_mtime_ms || host.collected_at_ms)}</small></div>
                  <div className="session-actions">
                    <button className="row-action" type="button" disabled={!session.resume_command} onClick={() => void copyResume(session)} aria-label="复制恢复命令">{copiedKey === session.key ? <Check size={15} /> : <Clipboard size={15} />}</button>
                    <button className="row-open" type="button" onClick={() => navigate(`/sessions/${encodeURIComponent(session.key)}`)} aria-label={`打开 ${sessionTitle(session)}`}><ChevronRight size={18} /></button>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <EmptyState icon={<Bot size={26} />} title="没有匹配的会话" detail="调整搜索词或状态筛选即可恢复完整列表。" />
          )}
        </section>
      </div>

      <aside className="attention-rail" aria-label="待处理">
        <div className="attention-heading"><div><span className="section-kicker">Attention</span><h2>待处理</h2></div><span className={cn("attention-count", attention.length > 0 && "has-items")}>{attention.length}</span></div>
        {attention.length ? <div className="attention-list">{attention.map((item) => (
          <button className={cn("attention-item", `attention-${item.tone}`)} key={item.id} type="button" onClick={() => item.key && navigate(`/sessions/${encodeURIComponent(item.key)}`)} disabled={!item.key}>
            <span className="attention-marker">{item.tone === "error" ? <ServerCrash size={16} /> : <CircleDot size={15} />}</span>
            <span><small>{item.label}</small><strong>{item.title}</strong><p>{item.detail}</p></span>
            {item.key ? <ChevronRight size={16} /> : null}
          </button>
        ))}</div> : <div className="attention-clear"><Check size={20} /><strong>当前没有阻塞项</strong><p>等待审批和主机错误会出现在这里。</p></div>}
        <div className="rail-footnote"><span className="pulse-dot" />每 15 秒刷新一次</div>
      </aside>
    </div>
  );
}
