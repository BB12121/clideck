import { useEffect, useMemo, useState, type FormEvent } from "react";
import { BellRing, Compass, KeyRound, Laptop, Plus, QrCode, Save, Server, ShieldCheck, Trash2, X } from "lucide-react";
import { Button, EmptyState, ErrorState, LoadingState, StatusPill, Surface } from "../../components/ui";
import { useFleet } from "../../context/FleetContext";
import { useToast } from "../../context/ToastContext";
import { fleetGateway } from "../../lib/client";
import type { HostConfig } from "../../lib/types";

interface HostForm {
  id: string;
  label: string;
  ssh: string;
  password: string;
  root: string;
  enable_actions: boolean;
}

const EMPTY_FORM: HostForm = { id: "", label: "", ssh: "", password: "", root: "", enable_actions: false };

export function InfrastructurePage() {
  const { workspace, loading, error, refresh } = useFleet();
  const { showToast } = useToast();
  const [formOpen, setFormOpen] = useState(false);
  const [form, setForm] = useState<HostForm>(EMPTY_FORM);
  const [editingId, setEditingId] = useState("");
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState("");
  const [candidates, setCandidates] = useState<Array<Record<string, unknown>>>([]);
  const [discovering, setDiscovering] = useState(false);
  const [pairing, setPairing] = useState<{ qr_svg: string; name: string; host: string; port: number; token_preview?: string } | null>(null);

  const snapshots = useMemo(() => new Map((workspace?.hosts || []).map((host) => [host.host_id, host])), [workspace]);

  useEffect(() => {
    if (!editingId) return;
    const host = workspace?.configuredHosts.find((item) => item.id === editingId);
    if (!host) return;
    setForm({ id: host.id, label: host.label, ssh: host.ssh || "", password: "", root: host.root || "", enable_actions: host.enable_actions });
  }, [editingId, workspace]);

  function resetForm() {
    setEditingId("");
    setForm(EMPTY_FORM);
    setFormOpen(false);
  }

  async function saveHost(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    try {
      await fleetGateway.saveHost(form);
      showToast(editingId ? "主机配置已更新" : "主机已添加", "success");
      resetForm();
      await refresh(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setSaving(false);
    }
  }

  async function removeHost(host: HostConfig) {
    setDeleting(host.id);
    try {
      await fleetGateway.deleteHost(host.id);
      showToast(`已移除 ${host.label}`, "success");
      await refresh(true);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setDeleting("");
    }
  }

  async function discover() {
    setDiscovering(true);
    try {
      const result = await fleetGateway.discoverHosts();
      setCandidates(result.hosts || []);
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setDiscovering(false);
    }
  }

  async function openPairing() {
    try {
      setPairing(await fleetGateway.pairing());
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    }
  }

  if (loading && !workspace) return <LoadingState label="正在读取主机配置" />;
  if (error && !workspace) return <ErrorState message={error} onRetry={() => void refresh(true)} />;
  if (!workspace) return null;

  return (
    <div className="infrastructure-workspace">
      <section className="console-intro compact-intro">
        <div><span className="section-kicker"><Server size={14} />Infrastructure</span><h1>主机只在这里管理。</h1><p>连接、权限和移动端入口集中在一个安静的配置面，不打断日常会话。</p></div>
        <Button variant="primary" onClick={() => { setFormOpen(true); setEditingId(""); setForm(EMPTY_FORM); }}><Plus size={17} />添加 SSH 主机</Button>
      </section>

      <div className="infrastructure-grid">
        <div className="infra-primary">
          <Surface className="host-registry">
            <div className="surface-heading"><div><span className="section-kicker">Host registry</span><h2>连接</h2></div><Button variant="ghost" busy={discovering} onClick={() => void discover()}><Compass size={16} />发现 VS Code 主机</Button></div>
            <div className="host-list">
              {workspace.configuredHosts.map((host) => {
                const snapshot = snapshots.get(host.id);
                const hostError = snapshot?.errors[0];
                const tone = hostError ? "stale" : snapshot ? "running" : "idle";
                return (
                  <article className="host-card" key={host.id}>
                    <div className="host-icon"><Laptop size={20} /></div>
                    <div className="host-copy"><div><strong>{host.label}</strong><StatusPill status={tone}>{hostError ? "异常" : snapshot ? "已采集" : "未采集"}</StatusPill></div><code>{host.ssh || "本机"}</code><p>{hostError?.message || `${snapshot?.sessions.length || 0} 个会话 · ${host.root || "默认根目录"}`}</p></div>
                    <div className="host-permissions"><span><KeyRound size={14} />{host.has_password ? "凭据已保存" : host.type === "local" ? "本机" : "无密码"}</span><span><ShieldCheck size={14} />{host.enable_actions ? "允许操作" : "只读"}</span></div>
                    <div className="host-actions"><Button variant="ghost" disabled={host.id === "local"} onClick={() => { setEditingId(host.id); setFormOpen(true); }}>编辑</Button><Button variant="ghost" busy={deleting === host.id} disabled={host.id === "local"} onClick={() => void removeHost(host)}><Trash2 size={15} /></Button></div>
                  </article>
                );
              })}
            </div>
            {candidates.length ? <div className="candidate-panel"><strong>从 SSH 配置发现</strong>{candidates.map((candidate, index) => <button type="button" key={String(candidate.id || index)} onClick={() => { setFormOpen(true); setForm({ ...EMPTY_FORM, id: String(candidate.id || ""), label: String(candidate.label || candidate.id || ""), ssh: String(candidate.ssh || "") }); }}><span>{String(candidate.label || candidate.id || "SSH host")}</span><code>{String(candidate.ssh || "")}</code><Plus size={15} /></button>)}</div> : null}
          </Surface>
        </div>

        <aside className="infra-side">
          <Surface className="preference-panel"><span className="section-kicker">Console preferences</span><h2>控制台偏好</h2><div className="preference-row"><span className="preference-icon"><BellRing size={18} /></span><span><strong>完成提醒</strong><small>任务完成时显示桌面通知</small></span><label className="switch"><input type="checkbox" checked={workspace.desktopNotificationsEnabled} onChange={async (event) => { try { await fleetGateway.saveNotifications(event.target.checked); await refresh(false); } catch (reason) { showToast(reason instanceof Error ? reason.message : String(reason), "error"); } }} /><span /></label></div><Button variant="secondary" onClick={async () => { try { await fleetGateway.testNotification(); showToast("测试通知已发送", "success"); } catch (reason) { showToast(reason instanceof Error ? reason.message : String(reason), "error"); } }}>发送测试通知</Button></Surface>
          <Surface className="pairing-card"><span className="pairing-icon"><QrCode size={22} /></span><div><span className="section-kicker">Mobile link</span><h2>连接移动端</h2><p>生成当前计算机的配对二维码。</p></div><Button variant="secondary" onClick={() => void openPairing()}>显示二维码</Button></Surface>
        </aside>
      </div>

      {formOpen ? <div className="dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) resetForm(); }}><form className="dialog-panel host-form" onSubmit={(event) => void saveHost(event)} aria-labelledby="host-form-title"><div className="dialog-head"><div><span className="section-kicker">SSH host</span><h2 id="host-form-title">{editingId ? "编辑主机" : "添加主机"}</h2></div><button className="icon-button" type="button" aria-label="关闭" onClick={resetForm}><X size={18} /></button></div><div className="form-grid"><label><span>ID</span><input required disabled={Boolean(editingId)} value={form.id} onChange={(event) => setForm({ ...form, id: event.target.value })} placeholder="gpu-a" /></label><label><span>名称</span><input required value={form.label} onChange={(event) => setForm({ ...form, label: event.target.value })} placeholder="GPU A" /></label><label className="span-2"><span>SSH 地址</span><input required value={form.ssh} onChange={(event) => setForm({ ...form, ssh: event.target.value })} placeholder="user@host:22" /></label><label><span>默认根目录</span><input value={form.root} onChange={(event) => setForm({ ...form, root: event.target.value })} placeholder="/workspace" /></label><label><span>{editingId ? "更新密码（留空则保持）" : "密码（可选）"}</span><input type="password" value={form.password} onChange={(event) => setForm({ ...form, password: event.target.value })} /></label></div><label className="permission-check"><input type="checkbox" checked={form.enable_actions} onChange={(event) => setForm({ ...form, enable_actions: event.target.checked })} /><span><strong>允许远程操作</strong><small>允许启动 screen 会话并发送输入</small></span></label><div className="dialog-actions"><Button variant="ghost" type="button" onClick={resetForm}>取消</Button><Button variant="primary" type="submit" busy={saving}><Save size={16} />保存主机</Button></div></form></div> : null}

      {pairing ? <div className="dialog-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) setPairing(null); }}><div className="dialog-panel pairing-dialog" role="dialog" aria-modal="true" aria-labelledby="pairing-title"><div className="dialog-head"><div><span className="section-kicker">Mobile link</span><h2 id="pairing-title">扫描连接 {pairing.name}</h2></div><button className="icon-button" type="button" aria-label="关闭" onClick={() => setPairing(null)}><X size={18} /></button></div><div className="pairing-content"><img src={pairing.qr_svg} alt="CliDeck 移动端配对二维码" /><dl><div><dt>地址</dt><dd>{pairing.host}:{pairing.port}</dd></div><div><dt>令牌</dt><dd>{pairing.token_preview || "已隐藏"}</dd></div></dl></div></div></div> : null}
    </div>
  );
}
