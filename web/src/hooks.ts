import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";

export function errorWords(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  return "Something went wrong. Please try again.";
}

export interface Loaded<T> {
  data: T | undefined;
  error: string;
  /** Ask again now. */
  refresh: () => Promise<void>;
  /** Put in a value already in hand, such as the answer to a POST. */
  set: (value: T) => void;
}

/**
 * Loads a value, and loads it again every `everyMs` while `everyMs` is a number.
 * Pass null to stop polling. A failed poll keeps the last good value.
 */
export function useLoad<T>(load: () => Promise<T>, everyMs: number | null = null): Loaded<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const loadRef = useRef(load);
  loadRef.current = load;
  const alive = useRef(true);

  const refresh = useCallback(async () => {
    try {
      const value = await loadRef.current();
      if (!alive.current) return;
      setData(value);
      setError("");
    } catch (caught) {
      if (alive.current) setError(errorWords(caught));
    }
  }, []);

  useEffect(() => {
    alive.current = true;
    void refresh();
    return () => {
      alive.current = false;
    };
  }, [refresh]);

  useEffect(() => {
    if (everyMs === null) return;
    const timer = window.setInterval(() => void refresh(), everyMs);
    return () => window.clearInterval(timer);
  }, [everyMs, refresh]);

  return { data, error, refresh, set: setData };
}

export interface Doing {
  busy: boolean;
  error: string;
  /** Runs the work, tracks busy and error, and returns true if it worked. */
  run: (work: () => Promise<unknown>) => Promise<boolean>;
  clear: () => void;
}

/** For a button that sends something: stops double sends and holds the error words. */
export function useDoing(): Doing {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const lock = useRef(false);
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const run = useCallback(async (work: () => Promise<unknown>) => {
    if (lock.current) return false;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await work();
      return true;
    } catch (caught) {
      if (alive.current) setError(errorWords(caught));
      return false;
    } finally {
      lock.current = false;
      if (alive.current) setBusy(false);
    }
  }, []);

  return { busy, error, run, clear: useCallback(() => setError(""), []) };
}
