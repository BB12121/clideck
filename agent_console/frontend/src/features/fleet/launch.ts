import type { HostConfig, HostSnapshot } from "../../lib/types";

function sshHome(config?: HostConfig | null): string {
  const target = String(config?.ssh || "").trim().split(/\s+/).at(-1) || "";
  const user = target.includes("@") ? target.slice(0, target.indexOf("@")) : "";
  if (!user) return "";
  return user === "root" ? "/root" : `/home/${user}`;
}

function parentProjectPath(cwd: string, projectName?: string | null): string {
  if (!projectName) return "";
  const suffix = `/${projectName}`;
  return cwd.endsWith(suffix) ? cwd.slice(0, -suffix.length) : "";
}

export function remotePathSuggestions(host?: HostSnapshot | null, config?: HostConfig | null): string[] {
  const suggestions = new Set<string>();
  const add = (value?: string | null) => {
    const path = String(value || "").trim();
    if (path) suggestions.add(path);
  };

  add(config?.root);
  add("~");
  add(sshHome(config));
  ["/volumes/home", "/workspace", "/mnt", "/data"].forEach(add);
  host?.sessions.forEach((session) => {
    add(session.cwd);
    if (session.cwd) add(parentProjectPath(session.cwd, session.project_name));
  });
  host?.screen_sessions.forEach((screen) => add(screen.cwd));

  return [...suggestions].slice(0, 30);
}

export function inferRemoteCwd(host?: HostSnapshot | null, config?: HostConfig | null): string {
  return String(
    config?.root
    || host?.sessions.find((session) => session.cwd)?.cwd
    || host?.screen_sessions.find((screen) => screen.cwd)?.cwd
    || sshHome(config)
    || "~",
  ).trim();
}
