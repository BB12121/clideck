import type { ButtonHTMLAttributes, HTMLAttributes, ReactNode } from "react";
import { LoaderCircle, RotateCcw } from "lucide-react";
import { cn } from "../lib/format";

export function Button({ className, children, variant = "secondary", busy, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger"; busy?: boolean }) {
  return (
    <button className={cn("button", `button-${variant}`, className)} {...props} disabled={props.disabled || busy}>
      {busy ? <LoaderCircle className="spin" size={16} aria-hidden="true" /> : null}
      {children}
    </button>
  );
}

export function IconButton({ label, className, children, ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return <button className={cn("icon-button", className)} type="button" aria-label={label} title={label} {...props}>{children}</button>;
}

export function StatusPill({ status, children }: { status: string; children?: ReactNode }) {
  const normalized = status.toLowerCase().replaceAll("_", "-");
  return <span className={cn("status-pill", `status-${normalized}`)}><span className="status-dot" aria-hidden="true" />{children || status.replaceAll("_", " ")}</span>;
}

export function Surface({ className, children, ...props }: HTMLAttributes<HTMLElement>) {
  return <section className={cn("surface", className)} {...props}>{children}</section>;
}

export function LoadingState({ label = "正在加载工作区" }: { label?: string }) {
  return <div className="loading-state"><LoaderCircle className="spin" size={20} /><span>{label}</span></div>;
}

export function ErrorState({ title = "无法加载", message, onRetry }: { title?: string; message: string; onRetry?: () => void }) {
  return (
    <div className="error-state" role="alert">
      <div><strong>{title}</strong><p>{message}</p></div>
      {onRetry ? <Button variant="secondary" onClick={onRetry}><RotateCcw size={15} />重试</Button> : null}
    </div>
  );
}

export function EmptyState({ icon, title, detail, action }: { icon?: ReactNode; title: string; detail: string; action?: ReactNode }) {
  return <div className="empty-state">{icon}<strong>{title}</strong><p>{detail}</p>{action}</div>;
}

export function Metric({ label, value, tone = "neutral" }: { label: string; value: string | number; tone?: string }) {
  return <div className={cn("metric-inline", `metric-${tone}`)}><span className="metric-number">{value}</span><span className="metric-name">{label}</span></div>;
}
