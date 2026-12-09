"use client";

import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "@/lib/api";
import { hasActiveImportJobs, type ReviewSummary } from "@/lib/import-polling";

export function useImportSummary(
  enabled: boolean,
  refresh = 0,
  onResult?: (summary: ReviewSummary) => void | Promise<void>,
) {
  const [summary, setSummary] = useState<ReviewSummary | null>(null);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);
  const [manual, setManual] = useState(0);
  const resultHandler = useRef(onResult);
  const lastSummary = useRef<ReviewSummary | null>(null);
  resultHandler.current = onResult;
  useEffect(() => {
    if (!enabled) {
      setChecking(false);
      return;
    }
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      setChecking(true);
      try {
        const next = await api<ReviewSummary>("/transactions/import/summary");
        if (!active) return;
        lastSummary.current = next;
        setSummary(next);
        setError("");
        await resultHandler.current?.(next);
        if (active && hasActiveImportJobs(next.jobs))
          timer = setTimeout(poll, 5000);
      } catch (e) {
        if (active) {
          setError(errorMessage(e));
          if (
            lastSummary.current &&
            hasActiveImportJobs(lastSummary.current.jobs)
          )
            timer = setTimeout(poll, 5000);
        }
      } finally {
        if (active) setChecking(false);
      }
    };
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [enabled, refresh, manual]);
  return {
    summary,
    error,
    checking,
    check: () => setManual((value) => value + 1),
  };
}
