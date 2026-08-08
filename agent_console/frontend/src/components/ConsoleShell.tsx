import { Activity, Bell, Clapperboard, FlaskConical, LayoutDashboard, Menu, MonitorCog, Radar, RefreshCw, Server, X } from "lucide-react";
import { useState, type ReactNode } from "react";
import { classicConsoleUrl } from "../lib/client";
import { cn, formatClock } from "../lib/format";
import type { AppRoute } from "../lib/router";
import { toAppUrl } from "../lib/router";
import { useFleet } from "../context/FleetContext";
import { IconButton } from "./ui";

interface ConsoleShellProps {
  route: AppRoute;
  navigate: (path: string) => void;
  children: ReactNode;
}

export function ConsoleShell({ route, navigate, children }: ConsoleShellProps) {
  const { workspace, refreshing, refresh } = useFleet();
  const [mobileNav, setMobileNav] = useState(false);
  const active = route.name === "infrastructure" ? "infrastructure" : "console";
  const closeAndGo = (path: string) => {
    setMobileNav(false);
    navigate(path);
  };
  return (
    <div className={cn("console-frame", route.name === "session" && "route-session")}>
      <aside className={cn("console-nav", mobileNav && "open")}>
        <div className="brand-lockup">
          <span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>
          <div><strong>CliDeck</strong><small>Agent console</small></div>
          <IconButton className="nav-close" label="关闭导航" onClick={() => setMobileNav(false)}><X size={18} /></IconButton>
        </div>
        <nav className="primary-nav" aria-label="控制台导航">
          <button className={cn("nav-item", active === "console" && "active")} type="button" onClick={() => closeAndGo("/")}>
            <LayoutDashboard size={18} /><span>控制台</span><small>会话与状态</small>
          </button>
          <button className={cn("nav-item", active === "infrastructure" && "active")} type="button" onClick={() => closeAndGo("/infrastructure")}>
            <Server size={18} /><span>主机</span><small>连接与配置</small>
          </button>
        </nav>
        <div className="nav-extension">
          <span className="nav-section-label">扩展模块</span>
          <button className="research-entry" type="button" onClick={() => closeAndGo("/research")}>
            <FlaskConical size={19} /><span><strong>科研工作台</strong><small>进入独立研究模式</small></span><span className="entry-arrow">↗</span>
          </button>
          <button className="research-entry scout-entry" type="button" onClick={() => closeAndGo("/idea-scout")}>
            <Radar size={19} /><span><strong>论文雷达</strong><small>发现与筛选研究线索</small></span><span className="entry-arrow">↗</span>
          </button>
          <button className="research-entry video-notes-entry" type="button" onClick={() => closeAndGo("/video-notes")}>
            <Clapperboard size={19} /><span><strong>视频笔记</strong><small>转写课程与研究分享</small></span><span className="entry-arrow">↗</span>
          </button>
        </div>
        <div className="nav-footer">
          <div className="collector-health"><Activity size={15} /><span>采集器</span><strong>{workspace?.hosts.length ?? 0} 台在线配置</strong></div>
          <a className="classic-link" href={classicConsoleUrl()}><MonitorCog size={15} />经典控制台</a>
        </div>
      </aside>
      {mobileNav ? <button className="nav-scrim" type="button" aria-label="关闭导航" onClick={() => setMobileNav(false)} /> : null}
      <div className="console-body">
        <header className="console-topbar">
          <IconButton className="mobile-menu" label="打开导航" onClick={() => setMobileNav(true)}><Menu size={20} /></IconButton>
          <div className="topbar-context">
            <span className="eyebrow">{route.name === "session" ? "会话工作台" : active === "infrastructure" ? "基础设施" : "运行总览"}</span>
            <strong>{route.name === "session" ? "连续对话与控制" : active === "infrastructure" ? "主机连接" : "现在需要关注什么"}</strong>
          </div>
          <div className="topbar-actions">
            <span className="last-updated">更新于 {formatClock(workspace?.last_refresh_ms)}</span>
            <IconButton label="通知"><Bell size={18} /></IconButton>
            <IconButton label="刷新" onClick={() => void refresh(true)} disabled={refreshing}><RefreshCw className={refreshing ? "spin" : ""} size={18} /></IconButton>
          </div>
        </header>
        <main className="console-main">{children}</main>
        <nav className="mobile-tabbar" aria-label="移动端控制台导航">
          <a className={active === "console" ? "active" : ""} href={toAppUrl("/")} onClick={(event) => { event.preventDefault(); navigate("/"); }}><LayoutDashboard size={18} /><span>控制台</span></a>
          <a className={active === "infrastructure" ? "active" : ""} href={toAppUrl("/infrastructure")} onClick={(event) => { event.preventDefault(); navigate("/infrastructure"); }}><Server size={18} /><span>主机</span></a>
          <a href={toAppUrl("/research")} onClick={(event) => { event.preventDefault(); navigate("/research"); }}><FlaskConical size={18} /><span>科研</span></a>
          <a href={toAppUrl("/idea-scout")} onClick={(event) => { event.preventDefault(); navigate("/idea-scout"); }}><Radar size={18} /><span>论文</span></a>
          <a href={toAppUrl("/video-notes")} onClick={(event) => { event.preventDefault(); navigate("/video-notes"); }}><Clapperboard size={18} /><span>视频</span></a>
        </nav>
      </div>
    </div>
  );
}
