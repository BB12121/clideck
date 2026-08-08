import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { fleetGateway } from "../lib/client";
import type { FleetWorkspace } from "../lib/types";

interface FleetContextValue {
  workspace: FleetWorkspace | null;
  loading: boolean;
  refreshing: boolean;
  error: string;
  refresh: (force?: boolean) => Promise<void>;
}

const FleetContext = createContext<FleetContextValue | null>(null);

export function FleetProvider({ children }: { children: ReactNode }) {
  const [workspace, setWorkspace] = useState<FleetWorkspace | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const requestRef = useRef<Promise<void> | null>(null);

  const refresh = useCallback(async (force = false) => {
    if (requestRef.current) return requestRef.current;
    const task = (async () => {
      if (workspace) setRefreshing(true);
      else setLoading(true);
      try {
        setWorkspace(await fleetGateway.workspace(force));
        setError("");
      } catch (reason) {
        setError(reason instanceof Error ? reason.message : String(reason));
      } finally {
        setLoading(false);
        setRefreshing(false);
        requestRef.current = null;
      }
    })();
    requestRef.current = task;
    return task;
  }, [workspace]);

  useEffect(() => {
    void refresh(false);
  }, []); // Load once for the console module.

  useEffect(() => {
    const id = window.setInterval(() => {
      if (!document.hidden) void refresh(true);
    }, 15_000);
    const onVisibility = () => {
      if (!document.hidden) void refresh(true);
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [refresh]);

  const value = useMemo(() => ({ workspace, loading, refreshing, error, refresh }), [workspace, loading, refreshing, error, refresh]);
  return <FleetContext.Provider value={value}>{children}</FleetContext.Provider>;
}

export function useFleet(): FleetContextValue {
  const value = useContext(FleetContext);
  if (!value) throw new Error("useFleet must be used inside FleetProvider");
  return value;
}
