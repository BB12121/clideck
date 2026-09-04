import { ArrowLeft, KeyRound, LockKeyhole, Plus, RefreshCw, Save, ServerCog, Trash2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { Button, ErrorState, LoadingState, Surface } from "../../components/ui";
import { useToast } from "../../context/ToastContext";
import { videoNotesGateway } from "../../lib/client";
import type { BiliNoteProviderSetting, BiliNoteSettings } from "../../lib/types";

interface Props {
  navigate: (path: string) => void;
}

const COOKIE_PLATFORMS = [
  ["bilibili", "哔哩哔哩"],
  ["youtube", "YouTube"],
  ["douyin", "抖音"],
  ["kuaishou", "快手"],
] as const;

export default function VideoNotesSettingsPage({ navigate }: Props) {
  const { showToast } = useToast();
  const [settings, setSettings] = useState<BiliNoteSettings | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [provider, setProvider] = useState({ id: "", name: "", api_key: "", base_url: "", type: "custom" });
  const [model, setModel] = useState({ provider_id: "", model_name: "" });
  const [dataRoot, setDataRoot] = useState("");
  const [cookies, setCookies] = useState<Record<string, string>>({});

  async function load() {
    setLoading(true);
    setError("");
    try {
      const result = await videoNotesGateway.settings();
      setSettings(result.settings);
      setDataRoot(result.settings.runtime.data_root || "");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => { void load(); }, []);

  async function run(label: string, action: () => Promise<void>) {
    setBusy(label);
    try {
      await action();
      await load();
    } catch (reason) {
      showToast(reason instanceof Error ? reason.message : String(reason), "error");
    } finally {
      setBusy("");
    }
  }

  if (loading && !settings) return <main className="video-notes-settings-page"><LoadingState label="正在读取视频笔记引擎设置" /></main>;
  if (error && !settings) return <main className="video-notes-settings-page"><ErrorState title="设置读取失败" message={error} onRetry={() => void load()} /></main>;
  if (!settings) return null;

  const healthOk = settings.health && (settings.health.ok === true || settings.health.code === 0);
  return (
    <main className="video-notes-settings-page">
      <header className="video-notes-settings-header">
        <button className="research-exit" type="button" onClick={() => navigate("/video-notes")}><ArrowLeft size={17} />返回视频研习室</button>
        <div><span className="section-kicker">VIDEO NOTES ENGINE</span><h1>视频笔记引擎设置</h1><p>保留 BiliNote 原版能力，在工作台内统一管理模型、下载凭据和存储位置。</p></div>
        <button className="video-notes-settings-refresh" type="button" aria-label="刷新设置" onClick={() => void load()}><RefreshCw size={16} /></button>
      </header>

      <div className="video-notes-settings-grid">
        <Surface className="video-notes-settings-card video-notes-settings-health">
          <CardTitle icon={<ServerCog size={17} />} title="引擎状态" detail="内置后端与运行环境" />
          <div className="video-notes-health-row"><span className={healthOk ? "health-dot online" : "health-dot"} />{healthOk ? "BiliNote API 正常" : "等待 BiliNote 后端"}<small>{settings.runtime.mode === "bundled" ? "项目内置模式" : "外置兼容模式"}</small>{!healthOk ? <Button busy={busy === "start-engine"} onClick={() => void run("start-engine", async () => { const result = await videoNotesGateway.startEngine(); if (!result.module.backend_running && !result.module.engine_ready && !result.module.starting) throw new Error(result.module.reason || "BiliNote 引擎启动失败。"); let running = Boolean(result.module.backend_running || result.module.engine_ready); for (let attempt = 0; attempt < 20 && !running; attempt += 1) { await delay(500); const report = await videoNotesGateway.status(); running = Boolean(report.module.backend_running || report.module.engine_ready); } if (!running) throw new Error("BiliNote 引擎启动超时，请检查依赖和日志。"); showToast("BiliNote 引擎已启动", "success"); })}>启动引擎</Button> : null}</div>
          <div className="video-notes-health-meta"><span>代码目录<strong>{settings.runtime.code_root}</strong></span><span>笔记目录<strong>{settings.runtime.note_output_dir}</strong></span><span>端口<strong>{settings.runtime.backend_port || "—"}</strong></span></div>
        </Surface>

        <Surface className="video-notes-settings-card">
          <CardTitle icon={<KeyRound size={17} />} title="模型供应商" detail="API Key 只写入本机，不会回显" />
          <div className="video-notes-provider-list">{settings.providers.map((item) => <ProviderRow key={item.id} item={item} onEdit={() => setProvider({ id: item.id, name: item.name, api_key: "", base_url: item.base_url || "", type: item.type || "custom" })} onDelete={() => void run(`delete-provider-${item.id}`, async () => { await videoNotesGateway.deleteProvider(item.id); })} busy={busy === `delete-provider-${item.id}`} />)}</div>
          <div className="video-notes-settings-form">
            <input aria-label="供应商名称" placeholder="供应商名称" value={provider.name} onChange={(event) => setProvider({ ...provider, name: event.target.value })} />
            <input aria-label="API Base URL" placeholder="API Base URL" value={provider.base_url} onChange={(event) => setProvider({ ...provider, base_url: event.target.value })} />
            <input aria-label="API Key" type="password" placeholder={provider.id ? "留空则保留现有 Key" : "API Key"} value={provider.api_key} onChange={(event) => setProvider({ ...provider, api_key: event.target.value })} />
            <div className="video-notes-provider-actions"><Button busy={busy === "provider-test"} disabled={!provider.id || !provider.base_url} onClick={() => void run("provider-test", async () => { const result = await videoNotesGateway.testProvider({ id: provider.id, api_key: provider.api_key || undefined, base_url: provider.base_url }); if (!result.test.ok) throw new Error("模型供应商连接失败。"); showToast("供应商连接测试成功", "success"); })}>测试连接</Button><Button variant="primary" busy={busy === "provider"} onClick={() => void run("provider", async () => { await videoNotesGateway.saveProvider(provider); setProvider({ id: "", name: "", api_key: "", base_url: "", type: "custom" }); })}><Save size={14} />保存供应商</Button></div>
          </div>
        </Surface>

        <Surface className="video-notes-settings-card">
          <CardTitle icon={<Plus size={17} />} title="笔记模型" detail="生成和学习对话共享同一模型列表" />
          <div className="video-notes-model-list">{settings.models.map((item) => <div key={String(item.id)}><span>{item.model_name}</span><small>{item.provider_id}</small><button type="button" aria-label={`删除模型 ${item.model_name}`} onClick={() => void run(`delete-model-${item.id}`, async () => { await videoNotesGateway.deleteModel(item.id); })}><Trash2 size={14} /></button></div>)}</div>
          <div className="video-notes-settings-form inline"><input aria-label="模型名称" placeholder="例如 gpt-5" value={model.model_name} onChange={(event) => setModel({ ...model, model_name: event.target.value })} /><select aria-label="模型供应商" value={model.provider_id} onChange={(event) => setModel({ ...model, provider_id: event.target.value })}><option value="">选择供应商</option>{settings.providers.map((item) => <option value={item.id} key={item.id}>{item.name}</option>)}</select><Button variant="primary" busy={busy === "model"} onClick={() => void run("model", async () => { await videoNotesGateway.createModel(model.provider_id, model.model_name); setModel({ provider_id: "", model_name: "" }); })}><Plus size={14} />添加</Button></div>
        </Surface>

        <Surface className="video-notes-settings-card">
          <CardTitle icon={<LockKeyhole size={17} />} title="下载 Cookie" detail="仅显示是否已配置，实际内容不会回显" />
          <div className="video-notes-cookie-list">{COOKIE_PLATFORMS.map(([platform, label]) => <label key={platform}><span>{label}<small>{settings.cookies[platform]?.cookie_configured ? `已配置 · ${settings.cookies[platform]?.cookie_preview}` : "未配置"}</small></span><input type="password" aria-label={`${label} Cookie`} placeholder="输入后保存" value={cookies[platform] || ""} onChange={(event) => setCookies({ ...cookies, [platform]: event.target.value })} /><Button busy={busy === `cookie-${platform}`} onClick={() => void run(`cookie-${platform}`, async () => { await videoNotesGateway.saveCookie(platform, cookies[platform] || ""); setCookies({ ...cookies, [platform]: "" }); })}>保存</Button></label>)}</div>
        </Surface>

        <Surface className="video-notes-settings-card video-notes-settings-runtime">
          <CardTitle icon={<ServerCog size={17} />} title="运行目录" detail="视频、转写、截图和笔记的统一数据根目录" />
          <input aria-label="BiliNote 数据目录" value={dataRoot} onChange={(event) => setDataRoot(event.target.value)} />
          <p>修改后需要重启工作台和 BiliNote 引擎才会生效。不会自动移动旧数据。</p>
          <Button variant="primary" busy={busy === "runtime"} onClick={() => void run("runtime", async () => { await videoNotesGateway.updateRuntime(dataRoot); })}><Save size={14} />保存目录</Button>
        </Surface>
      </div>
    </main>
  );
}

function CardTitle({ icon, title, detail }: { icon: ReactNode; title: string; detail: string }) {
  return <header className="video-notes-settings-card-title"><span>{icon}</span><div><h2>{title}</h2><p>{detail}</p></div></header>;
}

function ProviderRow({ item, onEdit, onDelete, busy }: { item: BiliNoteProviderSetting; onEdit: () => void; onDelete: () => void; busy: boolean }) {
  return <div className="video-notes-provider-row"><div><strong>{item.name}</strong><small>{item.base_url || "未设置 Base URL"} · {item.api_key_configured ? `已配置 ${maskPreview(item.api_key_preview)}` : "未配置 Key"}</small></div><button type="button" onClick={onEdit}>编辑</button><button type="button" aria-label={`删除供应商 ${item.name}`} onClick={onDelete} disabled={busy}><Trash2 size={14} /></button></div>;
}

function maskPreview(value: string): string {
  if (!value) return "****";
  if (value.includes("*")) return value;
  return "****";
}

function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, milliseconds));
}
