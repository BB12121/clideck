import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { ArrowDown, ArrowLeft, Check, CircleStop, Clipboard, CornerDownLeft, History, LoaderCircle, Monitor, PanelRight, Play, RefreshCw, ShieldQuestion, Terminal, X } from "lucide-react";
import { Button, EmptyState, ErrorState, LoadingState, StatusPill } from "../../components/ui";
import { useFleet } from "../../context/FleetContext";
import { useToast } from "../../context/ToastContext";
import { sessionGateway } from "../../lib/client";
import { compactId, formatAge, normalizeTimeline, sessionTitle } from "../../lib/format";
import { extractScreenApprovalSummary, extractTimelineApprovalSummary, renderTerminalCapture } from "../../lib/terminal";
import type { ScreenApprovalSummary } from "../../lib/terminal";
import type { ApprovalRequest, ChatMessage, SessionWorkspace } from "../../lib/types";
import { availableScreenSessions, canResumeRemoteSession, mergeLatestTimeline, prependOlderTimeline, reconcilePendingMessages, screenSessionLabel, screenSessionValue } from "./session";

const PENDING_REFRESH_DELAYS = [700, 2_200, 5_000, 10_000, 20_000, 45_000];

export function SessionPage({ sessionKey, navigate }: { sessionKey: string; navigate: (path: string) => void }) {
  const { workspace: fleet } = useFleet();
  const { showToast } = useToast();
  const [workspace, setWorkspace] = useState<SessionWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [interrupting, setInterrupting] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [assigningScreen, setAssigningScreen] = useState(false);
  const [resumingRemote, setResumingRemote] = useState(false);
  const [screenAction, setScreenAction] = useState("");
  const [resolving, setResolving] = useState("");
  const [optimistic, setOptimistic] = useState<ChatMessage[]>([]);
  const [copied, setCopied] = useState("");
  const [detailsOpen, setDetailsOpen] = useState(false);
  const chatRef = useRef<HTMLDivElement>(null);
  const conversationEndRef = useRef<HTMLDivElement>(null);
  const workspaceRef = useRef<SessionWorkspace | null>(null);
  const optimisticRef = useRef<ChatMessage[]>([]);
  const hasLoadedOlderRef = useRef(false);
  const loadingOlderRef = useRef(false);
  const pendingScrollRestoreRef = useRef<{ height: number; top: number } | null>(null);
  const nearBottomRef = useRef(true);
  const initialScrollRef = useRef(true);
  const refreshTimersRef = useRef<number[]>([]);

  const load = useCallback(async (quiet = false) => {
    if (quiet) setRefreshing(true);
    else setLoading(true);
    try {
      const latest = await sessionGateway.workspace(sessionKey);
      const current = workspaceRef.current;
      const next = quiet && hasLoadedOlderRef.current && current
        ? {
            ...latest,
            detail: {
              ...latest.detail,
              timeline: mergeLatestTimeline(current.detail.timeline, latest.detail.timeline),
              next_before: current.detail.next_before,
              has_more: current.detail.has_more,
            },
          }
        : latest;
      workspaceRef.current = next;
      setWorkspace(next);
      const reconciled = reconcilePendingMessages(optimisticRef.current, normalizeTimeline(next.detail.timeline));
      optimisticRef.current = reconciled;
      setOptimistic(reconciled);
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [sessionKey]);

  useEffect(() => {
    workspaceRef.current = null;
    optimisticRef.current = [];
    hasLoadedOlderRef.current = false;
    pendingScrollRestoreRef.current = null;
    nearBottomRef.current = true;
    initialScrollRef.current = true;
    setWorkspace(null);
    setOptimistic([]);
    void load(false);
    return () => {
      refreshTimersRef.current.forEach((id) => window.clearTimeout(id));
      refreshTimersRef.current = [];
    };
  }, [load]);

  useEffect(() => {
    const id = window.setInterval(() => {
      if (!document.hidden && ["running", "waiting"].includes(workspace?.detail.session.status || "")) void load(true);
    }, 5_000);
    return () => window.clearInterval(id);
  }, [workspace?.detail.session.status, load]);

  const messages = useMemo(() => [...normalizeTimeline(workspace?.detail.timeline || []), ...optimistic], [workspace, optimistic]);
  const terminalFrame = useMemo(() => renderTerminalCapture(workspace?.detail.terminal_capture || ""), [workspace?.detail.terminal_capture]);
  const screenApprovalSummary = useMemo(() => extractScreenApprovalSummary(terminalFrame), [terminalFrame]);
  const timelineApprovalSummary = useMemo(() => extractTimelineApprovalSummary(workspace?.detail.timeline || []), [workspace?.detail.timeline]);
  const approvalSummary = screenApprovalSummary || timelineApprovalSummary;
  const session = workspace?.detail.session;
  const hostSnapshot = fleet?.hosts.find((host) => host.host_id === session?.host_id);
  const screenOptions = useMemo(() => {
    const seen = new Set<string>();
    const available = availableScreenSessions(
      hostSnapshot?.screen_sessions || [],
      hostSnapshot?.sessions || [],
      session?.key,
    );
    const options = available.flatMap((screen) => {
      const value = screenSessionValue(screen);
      if (!value || seen.has(value)) return [];
      seen.add(value);
      return [{ value, label: screenSessionLabel(screen) || value }];
    });
    if (session?.screen_session && !seen.has(session.screen_session)) {
      options.unshift({ value: session.screen_session, label: session.screen_session });
    }
    return options;
  }, [hostSnapshot?.screen_sessions, hostSnapshot?.sessions, session?.key, session?.screen_session]);
  const canSend = Boolean(session && (session.screen_session || session.tmux_pane || (session.host_id === "local" && session.platform === "codex" && session.session_id)));
  const canRemoteResume = canResumeRemoteSession(session);
  const hasPendingThinking = optimistic.some((message) => message.pendingThinking);
  const canInterrupt = Boolean(session && (sending || hasPendingThinking || (session.status === "running" && (session.screen_session || session.tmux_pane || session.host_id === "local"))));
  const screenNeedsApproval = Boolean(
    session?.screen_session
      && session.status === "waiting"
      && session.evidence?.includes("screen_permission_prompt")
      && (!terminalFrame || screenApprovalSummary),
  );
  const approvalCount = (workspace?.approvals.length || 0) + (screenNeedsApproval ? 1 : 0);

  useLayoutEffect(() => {
    const node = chatRef.current;
    if (!node) return;
    const restore = pendingScrollRestoreRef.current;
    if (restore) {
      pendingScrollRestoreRef.current = null;
      const restorePosition = () => {
        node.scrollTop = restore.top + Math.max(0, node.scrollHeight - restore.height);
      };
      window.requestAnimationFrame(() => {
        restorePosition();
        window.requestAnimationFrame(restorePosition);
      });
      return;
    }
    if (initialScrollRef.current || nearBottomRef.current) {
      initialScrollRef.current = false;
      const scrollToBottom = () => {
        node.scrollTop = node.scrollHeight;
        if (node.scrollHeight <= node.clientHeight + 2) conversationEndRef.current?.scrollIntoView({ block: "end" });
      };
      window.requestAnimationFrame(() => {
        scrollToBottom();
        window.requestAnimationFrame(scrollToBottom);
      });
    }
  }, [approvalCount, messages.length, workspace?.detail.timeline.length]);

  function schedulePendingRefresh() {
    refreshTimersRef.current.forEach((id) => window.clearTimeout(id));
    refreshTimersRef.current = PENDING_REFRESH_DELAYS.map((delay) => window.setTimeout(() => {
      if (optimisticRef.current.some((message) => message.pendingThinking)) void load(true);
    }, delay));
  }

  async function sendMessage() {
    const value = text.trim();
    if (!session || !value || !canSend) return;
    setSending(true);
    setText("");
    const turnId = Date.now();
    const pendingTurn: ChatMessage[] = [
      { id: `pending-user-${turnId}`, kind: "user", label: "你", text: value, pendingUser: true },
      { id: `pending-agent-${turnId}`, kind: "assistant", label: "Agent", text: "正在处理…", pendingThinking: true, userText: value },
    ];
    optimisticRef.current = [...optimisticRef.current, ...pendingTurn];
    setOptimistic(optimisticRef.current);
    try {
      await sessionGateway.send(session, value);
      schedulePendingRefresh();
    } catch (reason) {
      setText(value);
      optimisticRef.current = optimisticRef.current.filter((message) => !message.id.endsWith(String(turnId)));
      setOptimistic(optimisticRef.current);
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSending(false);
    }
  }

  async function interrupt() {
    setInterrupting(true);
    try {
      await sessionGateway.interrupt(sessionKey);
      refreshTimersRef.current.forEach((id) => window.clearTimeout(id));
      refreshTimersRef.current = [];
      optimisticRef.current = optimisticRef.current.filter((message) => !message.pendingThinking);
      setOptimistic(optimisticRef.current);
      showToast("已发送中断信号", "success");
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setInterrupting(false);
    }
  }

  async function resolveApproval(approvalId: string, decision: string) {
    setResolving(`${approvalId}:${decision}`);
    try {
      await sessionGateway.resolveApproval(sessionKey, approvalId, decision);
      showToast("审批决定已发送", "success");
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setResolving("");
    }
  }

  async function loadOlder() {
    const current = workspaceRef.current;
    const before = current?.detail.next_before;
    if (before == null || !current || loadingOlderRef.current) return;
    const node = chatRef.current;
    if (node) pendingScrollRestoreRef.current = { height: node.scrollHeight, top: node.scrollTop };
    loadingOlderRef.current = true;
    setLoadingOlder(true);
    try {
      const older = await sessionGateway.timeline(sessionKey, before);
      const latestCurrent = workspaceRef.current;
      if (!latestCurrent) return;
      const next = {
        ...latestCurrent,
        detail: {
          ...latestCurrent.detail,
          timeline: prependOlderTimeline(latestCurrent.detail.timeline, older.timeline),
          next_before: older.next_before,
          has_more: older.has_more,
        },
      };
      hasLoadedOlderRef.current = true;
      workspaceRef.current = next;
      setWorkspace(next);
    } catch (reason) {
      pendingScrollRestoreRef.current = null;
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      loadingOlderRef.current = false;
      setLoadingOlder(false);
    }
  }

  async function assignScreen(screenSession: string) {
    setAssigningScreen(true);
    try {
      await sessionGateway.assignScreen(sessionKey, screenSession);
      showToast(screenSession ? `已绑定 ${screenSession}` : "已清除 Screen 绑定", "success");
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setAssigningScreen(false);
    }
  }

  async function sendScreenAction(action: string) {
    setScreenAction(action);
    try {
      const result = await sessionGateway.screenKey(sessionKey, action);
      if (result.confirmed === false && result.pending_confirmation === true) {
        showToast("操作已发送，终端状态仍在刷新，请勿重复点击", "info");
      } else {
        showToast("Screen 操作已确认", "success");
      }
      await new Promise((resolve) => window.setTimeout(resolve, 900));
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setScreenAction("");
    }
  }

  async function resumeRemote() {
    setResumingRemote(true);
    try {
      await sessionGateway.resumeRemote(sessionKey);
      showToast("已在新 Screen 中恢复该会话", "success");
      await load(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setResumingRemote(false);
    }
  }

  function handleConversationScroll() {
    const node = chatRef.current;
    if (!node) return;
    nearBottomRef.current = node.scrollHeight - node.scrollTop - node.clientHeight <= 96;
    if (node.scrollTop <= 48 && workspaceRef.current?.detail.has_more) void loadOlder();
  }

  async function copy(value: string, key: string) {
    await navigator.clipboard.writeText(value);
    setCopied(key);
    window.setTimeout(() => setCopied(""), 1_200);
  }

  if (loading && !workspace) return <LoadingState label="正在恢复会话时间线" />;
  if (error && !workspace) return <ErrorState title="无法打开会话" message={error} onRetry={() => void load(false)} />;
  if (!workspace || !session) return null;

  return (
    <div className="session-workspace">
      <header className="session-toolbar">
        <button className="back-link" type="button" onClick={() => navigate("/")}><ArrowLeft size={17} />返回控制台</button>
        <div className="session-heading"><div className="session-heading-line"><StatusPill status={session.status} /><h1>{sessionTitle(session)}</h1></div><p>{workspace.detail.host.label} · {session.platform}/{session.source} · {session.cwd || "没有工作目录"}</p></div>
        <div className="session-toolbar-actions"><button className="icon-button mobile-details" type="button" aria-label="显示会话详情" onClick={() => setDetailsOpen(true)}><PanelRight size={18} /></button><Button variant="secondary" busy={refreshing} onClick={() => void load(true)}><RefreshCw size={15} />刷新</Button>{canInterrupt ? <Button variant="danger" busy={interrupting} onClick={() => void interrupt()}><CircleStop size={15} />中断</Button> : null}</div>
      </header>

      <div className="session-stage">
        <div className="conversation-pane">
          <div className="conversation-scroll" ref={chatRef} onScroll={handleConversationScroll}>
            {workspace.detail.has_more ? <button className="load-older" type="button" disabled={loadingOlder} onClick={() => void loadOlder()}>{loadingOlder ? <LoaderCircle className="spin" size={15} /> : <History size={15} />}{loadingOlder ? "正在载入更早对话" : "载入更早的事件"}</button> : null}
            {messages.length ? <div className="message-stream">{messages.map((message) => <MessageBubble key={message.id} message={message} copied={copied === message.id} onCopy={() => void copy(message.text, message.id)} />)}</div> : <EmptyState icon={<Terminal size={25} />} title="这段会话还没有可显示的对话" detail="系统事件会被折叠，新的提示词会出现在这里。" />}
            <SessionApprovalGate
              approvals={workspace.approvals}
              screenSession={screenNeedsApproval ? session.screen_session : null}
              confirmedPermission={Boolean(session.evidence?.includes("screen_permission_prompt"))}
              terminalFrame={terminalFrame}
              approvalSummary={approvalSummary}
              resolving={resolving}
              screenAction={screenAction}
              onResolve={resolveApproval}
              onScreenAction={sendScreenAction}
            />
            {canRemoteResume ? (
              <section className="remote-resume-gate" aria-labelledby="remote-resume-title">
                <span className="remote-resume-icon"><Terminal size={20} /></span>
                <div>
                  <span className="section-kicker">当前会话</span>
                  <h2 id="remote-resume-title">这个会话还没有运行中的终端</h2>
                  <p>会话记录仍然完整。恢复后会创建独立 Screen，并继续 <code>{compactId(session.session_id || session.key, 20)}</code>。</p>
                </div>
                <Button variant="primary" busy={resumingRemote} onClick={() => void resumeRemote()}><Play size={15} />恢复当前会话</Button>
              </section>
            ) : null}
            {terminalFrame && !screenNeedsApproval ? <details className="terminal-capture"><summary><Monitor size={15} />终端画面</summary><pre>{terminalFrame}</pre></details> : null}
            {workspace.detail.terminal_error ? <div className="inline-warning">终端读取失败：{workspace.detail.terminal_error}</div> : null}
            <div className="conversation-end-anchor" ref={conversationEndRef} aria-hidden="true" />
          </div>
          <div className="composer-wrap">
            <div className="session-composer-new">
              <textarea value={text} disabled={!canSend || sending} onChange={(event) => setText(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void sendMessage(); } }} placeholder={canSend ? `继续 ${sessionTitle(session)}…` : "这个会话没有可用的交互终端"} />
              <Button variant="primary" className="send-button" disabled={!text.trim() || !canSend} busy={sending} onClick={() => void sendMessage()}>{sending ? "发送中" : "发送"}<CornerDownLeft size={16} /></Button>
            </div>
            <div className="composer-hint"><span>Enter 发送 · Shift Enter 换行</span><span>{session.screen_session ? `screen ${session.screen_session}` : session.tmux_pane ? `tmux ${session.tmux_pane}` : session.platform === "codex" ? "Codex resume" : "只读"}</span></div>
          </div>
        </div>

        <aside className={`session-inspector ${detailsOpen ? "open" : ""}`}>
          <div className="inspector-mobile-head"><strong>会话详情</strong><button className="icon-button" type="button" aria-label="关闭详情" onClick={() => setDetailsOpen(false)}><X size={17} /></button></div>
          <section className="inspector-section"><span className="section-kicker">Context</span><h2>上下文</h2><dl className="detail-list"><div><dt>会话</dt><dd title={session.session_id || session.key}>{compactId(session.session_id || session.key, 12)}</dd></div><div><dt>模型</dt><dd>{session.model || "默认"}</dd></div><div><dt>来源</dt><dd>{session.platform} / {session.source}</dd></div><div><dt>最近活动</dt><dd>{formatAge(session.transcript_mtime_ms)}</dd></div><div><dt>置信度</dt><dd>{session.confidence}</dd></div></dl>{session.resume_command ? <Button variant="secondary" className="copy-command" onClick={() => void copy(session.resume_command || "", "resume")}><Clipboard size={15} />{copied === "resume" ? "已复制" : "复制恢复命令"}</Button> : null}</section>

          {screenOptions.length ? (
            <section className="inspector-section">
              <span className="section-kicker">Terminal</span><h2>交互终端</h2>
              <label className="inspector-field">
                <span>Screen 绑定</span>
                <select disabled={assigningScreen} value={session.screen_session || ""} onChange={(event) => void assignScreen(event.target.value)}>
                  <option value="">未绑定</option>
                  {screenOptions.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                </select>
              </label>
              <small className="inspector-note">绑定只用于已有的对应终端，不会切换 Screen 中正在运行的 Codex 会话。</small>
            </section>
          ) : null}

          {!canSend && session.host_id === "local" && session.resume_command ? <section className="inspector-section resume-section"><span className="section-kicker">Resume</span><h2>在本机继续</h2><p>这个会话没有挂在终端上，可以在新的窗口中恢复。</p><Button variant="primary" onClick={async () => { try { await sessionGateway.openLocalResume(sessionKey); showToast("已打开本机会话", "success"); } catch (reason) { showToast(reason instanceof Error ? reason.message : String(reason), "error"); } }}><Play size={15} />打开恢复会话</Button></section> : null}
        </aside>
        {detailsOpen ? <button className="inspector-scrim" type="button" aria-label="关闭详情" onClick={() => setDetailsOpen(false)} /> : null}
      </div>
    </div>
  );
}

function approvalDetail(approval: ApprovalRequest): string {
  const detail = approval.reason || approval.detail;
  if (typeof detail === "string" && detail.trim()) return detail.trim();
  if (approval.params && Object.keys(approval.params).length) return JSON.stringify(approval.params, null, 2);
  return "Agent 请求执行一项需要你确认的操作。";
}

export function SessionApprovalGate({
  approvals,
  screenSession,
  confirmedPermission,
  terminalFrame,
  approvalSummary,
  resolving,
  screenAction,
  onResolve,
  onScreenAction,
}: {
  approvals: ApprovalRequest[];
  screenSession?: string | null;
  confirmedPermission: boolean;
  terminalFrame: string;
  approvalSummary?: ScreenApprovalSummary | null;
  resolving: string;
  screenAction: string;
  onResolve: (approvalId: string, decision: string) => void | Promise<void>;
  onScreenAction: (action: string) => void | Promise<void>;
}) {
  if (!approvals.length && !screenSession) return null;
  const requestCount = approvals.length + (screenSession ? 1 : 0);
  const screenStateMismatch = Boolean(screenSession && !confirmedPermission);
  const screenApproval = approvalSummary || extractScreenApprovalSummary(terminalFrame);

  return (
    <section className="approval-gate" aria-labelledby="approval-gate-title" aria-live="polite">
      <header className="approval-gate-head">
        <span className="approval-gate-icon" aria-hidden="true"><ShieldQuestion size={20} /></span>
        <div>
          <span className="section-kicker">{screenStateMismatch && !approvals.length ? "需要重新确认" : "需要你决定"}</span>
          <h2 id="approval-gate-title">{screenStateMismatch && !approvals.length ? "记录与当前 Screen 状态不一致" : requestCount === 1 ? "Agent 已暂停，等待你的决定" : `${requestCount} 个操作正在等待你的决定`}</h2>
          <p>{screenStateMismatch && !approvals.length ? "系统保留了待处理记录，但远程终端现在没有显示审批界面。" : "确认后会从这里继续，不需要离开当前对话。"}</p>
        </div>
        <span className="approval-waiting-badge"><i aria-hidden="true" />等待中</span>
      </header>

      <div className="approval-gate-requests">
        {approvals.map((approval) => (
          <article className="approval-request" key={approval.id}>
            <div className="approval-request-copy">
              <span className="approval-source">Codex 审批</span>
              <strong>{approval.title || approval.method || "Agent 请求操作"}</strong>
              <pre>{approvalDetail(approval)}</pre>
            </div>
            <div className="approval-actions" aria-label="审批操作">
              <Button variant="primary" disabled={Boolean(resolving)} busy={resolving === `${approval.id}:accept`} onClick={() => void onResolve(approval.id, "accept")}>允许并继续</Button>
              <Button variant="secondary" disabled={Boolean(resolving)} busy={resolving === `${approval.id}:acceptForSession`} onClick={() => void onResolve(approval.id, "acceptForSession")}>本次会话允许</Button>
              <Button variant="ghost" disabled={Boolean(resolving)} busy={resolving === `${approval.id}:decline`} onClick={() => void onResolve(approval.id, "decline")}>拒绝</Button>
              <Button variant="danger" disabled={Boolean(resolving)} busy={resolving === `${approval.id}:cancel`} onClick={() => void onResolve(approval.id, "cancel")}>终止</Button>
            </div>
          </article>
        ))}

        {screenSession ? (
          <article className="approval-request screen-approval-request">
            <div className="approval-request-copy">
              <span className="approval-source"><Monitor size={13} />远程 Screen</span>
              <strong>{confirmedPermission ? "允许 Agent 继续当前操作？" : "这个待处理记录目前无法直接审批"}</strong>
              <p>{confirmedPermission ? "已在当前 Screen 中确认权限请求，Agent 正停在选择步骤。" : "会话可能已经离开该请求，或绑定到了其他 Screen。审批按钮已暂停，避免把按键误输入到普通对话框。"}</p>
              <code>screen {screenSession}</code>
            </div>
            {confirmedPermission && screenApproval ? (
              <div className="screen-approval-brief">
                <div className="screen-approval-brief-head">
                  <span>申请内容</span>
                  <small>{screenApproval.prompt}</small>
                </div>
                {screenApproval.notes.length ? <ul>{screenApproval.notes.map((note) => <li key={note}>{note}</li>)}</ul> : null}
                {screenApproval.content ? <pre>{screenApproval.truncated ? `…\n${screenApproval.content}` : screenApproval.content}</pre> : <p>当前终端没有提供更具体的操作内容。</p>}
              </div>
            ) : null}
            {terminalFrame ? (
              <details className="approval-terminal">
                <summary><span><Monitor size={14} />查看当前终端</span><ArrowDown size={14} aria-hidden="true" /></summary>
                <pre>{terminalFrame}</pre>
              </details>
            ) : null}
            {confirmedPermission ? (
              <div className="approval-actions" aria-label="Screen 审批操作">
                <Button variant="primary" disabled={Boolean(screenAction)} busy={screenAction === "accept"} onClick={() => void onScreenAction("accept")}>允许并继续</Button>
                <Button variant="secondary" disabled={Boolean(screenAction)} busy={screenAction === "acceptForSession"} onClick={() => void onScreenAction("acceptForSession")}>本次会话允许</Button>
                <Button variant="ghost" disabled={Boolean(screenAction)} busy={screenAction === "decline"} onClick={() => void onScreenAction("decline")}>拒绝</Button>
                <Button variant="danger" disabled={Boolean(screenAction)} busy={screenAction === "cancel"} onClick={() => void onScreenAction("cancel")}>终止</Button>
              </div>
            ) : null}
            <details className="manual-screen-keys">
              <summary>手动按键</summary>
              <div className="screen-key-row">
                {[{ action: "enter", label: "Enter" }, { action: "up", label: "↑" }, { action: "down", label: "↓" }, { action: "escape", label: "Esc" }, { action: "ctrl_c", label: "Ctrl-C" }].map((item) => (
                  <Button variant="ghost" key={item.action} disabled={Boolean(screenAction)} busy={screenAction === item.action} onClick={() => void onScreenAction(item.action)}>{item.label}</Button>
                ))}
              </div>
            </details>
          </article>
        ) : null}
      </div>
    </section>
  );
}

export function MessageBubble({ message, copied, onCopy }: { message: ChatMessage; copied: boolean; onCopy: () => void }) {
  if (message.kind === "tool" || message.kind === "system") {
    return <details className={`message-detail detail-${message.kind}`}><summary><span>{message.label}</span><strong>{message.text.replace(/\s+/g, " ").slice(0, 110)}</strong><button type="button" aria-label="复制内容" onClick={(event) => { event.preventDefault(); event.stopPropagation(); onCopy(); }}>{copied ? <Check size={14} /> : <Clipboard size={14} />}</button></summary><pre>{message.text}</pre></details>;
  }
  return (
    <article className={`message-bubble message-${message.kind}`}>
      <header><span>{message.label}</span>{message.createdAt ? <time>{new Date(message.createdAt).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time> : null}<button type="button" aria-label="复制消息" onClick={onCopy}>{copied ? <Check size={14} /> : <Clipboard size={14} />}</button></header>
      <div className="markdown-body"><ReactMarkdown remarkPlugins={[remarkGfm]} components={{
        a: ({ children, ...props }) => <a {...props} target="_blank" rel="noreferrer">{children}</a>,
        table: ({ children, ...props }) => <div className="markdown-table-scroll" role="region" aria-label="可横向滚动的表格" tabIndex={0}><table {...props}>{children}</table></div>,
      }}>{message.text}</ReactMarkdown></div>
      {message.pendingThinking ? <span className="thinking-line"><LoaderCircle className="spin" size={14} />Agent 正在工作</span> : null}
    </article>
  );
}
