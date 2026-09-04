import { useCallback, useEffect, useState } from "react";
import { appBasePath } from "./client";

export type AppRoute =
  | { name: "console" }
  | { name: "infrastructure" }
  | { name: "session"; key: string }
  | { name: "research"; projectId?: string }
  | { name: "idea-scout"; libraryId?: string }
  | { name: "video-notes" }
  | { name: "video-notes-settings" }
  | { name: "not-found" };

function relativePath(): string {
  const base = appBasePath();
  const path = window.location.pathname;
  return base && path.startsWith(base) ? path.slice(base.length) || "/" : path;
}

export function currentRoute(): AppRoute {
  const path = relativePath().replace(/\/+$/, "") || "/";
  if (path === "/") return { name: "console" };
  if (path === "/infrastructure") return { name: "infrastructure" };
  if (path === "/research") return { name: "research" };
  if (path.startsWith("/research/")) return { name: "research", projectId: decodeURIComponent(path.slice(10)) };
  if (path === "/idea-scout") return { name: "idea-scout" };
  if (path.startsWith("/idea-scout/")) return { name: "idea-scout", libraryId: decodeURIComponent(path.slice(12)) };
  if (path === "/video-notes") return { name: "video-notes" };
  if (path === "/video-notes/settings") return { name: "video-notes-settings" };
  if (path.startsWith("/sessions/")) return { name: "session", key: decodeURIComponent(path.slice(10)) };
  return { name: "not-found" };
}

export function toAppUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${appBasePath()}${normalized}` || "/";
}

export function navigate(path: string, options?: { replace?: boolean }): void {
  const target = toAppUrl(path);
  if (options?.replace) window.history.replaceState({}, "", target);
  else window.history.pushState({}, "", target);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function useRoute(): [AppRoute, (path: string, options?: { replace?: boolean }) => void] {
  const [route, setRoute] = useState<AppRoute>(() => currentRoute());
  useEffect(() => {
    const handleRoute = () => setRoute(currentRoute());
    window.addEventListener("popstate", handleRoute);
    return () => window.removeEventListener("popstate", handleRoute);
  }, []);
  const go = useCallback((path: string, options?: { replace?: boolean }) => navigate(path, options), []);
  return [route, go];
}
