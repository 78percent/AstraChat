import { useCallback, useEffect, useRef, useState, type SetStateAction } from 'react';
import { useAccountApi } from '../api/account-scope';
import { clearLiveCache, type LiveBootstrap } from '../api/live-data';
import { RequestScope } from './model';

type VisibilitySource = {
  readonly hidden: boolean;
  addEventListener(type: 'visibilitychange', listener: () => void): void;
  removeEventListener(type: 'visibilitychange', listener: () => void): void;
};

function safeSerialize(value: unknown): string | null {
  try {
    return JSON.stringify(value);
  } catch {
    return null;
  }
}

export function startSerialPoll(
  task: () => Promise<void>,
  intervalMs: number,
  doc: VisibilitySource | null = typeof document !== 'undefined' ? document : null,
): () => void {
  let stopped = false;
  let running = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const schedule = () => {
    if (stopped || intervalMs <= 0 || doc?.hidden) return;
    clearTimeout(timer);
    timer = setTimeout(() => { void run(); }, intervalMs);
  };

  const run = async () => {
    if (stopped || running || doc?.hidden) return;
    running = true;
    clearTimeout(timer);
    try {
      await task();
    } finally {
      running = false;
      schedule();
    }
  };

  const onVisibilityChange = () => {
    if (stopped) return;
    if (doc?.hidden) {
      clearTimeout(timer);
    } else if (!running) {
      void run();
    }
  };

  doc?.addEventListener('visibilitychange', onVisibilityChange);
  void run();

  return () => {
    stopped = true;
    clearTimeout(timer);
    doc?.removeEventListener('visibilitychange', onVisibilityChange);
  };
}

export function useResource<T>(load: (signal: AbortSignal) => Promise<T>, poll = 0) {
  const [data, storeData] = useState<T | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const scope = useRef(new RequestScope());
  const controller = useRef<AbortController | null>(null);
  const lastSerialized = useRef<string | null>(null);
  const hasLoaded = useRef(false);
  const manualRefresh = useRef<Promise<void> | null>(null);

  const runLoad = useCallback((background: boolean): Promise<void> => {
    if (background && manualRefresh.current) {
      return manualRefresh.current;
    }
    const exec = (async () => {
      controller.current?.abort();
      const abort = new AbortController();
      controller.current = abort;
      const ticket = scope.current.begin();
      if (!background) setLoading(true);
      try {
        const value = await load(abort.signal);
        if (!abort.signal.aborted && scope.current.current(ticket)) {
          const serialized = safeSerialize(value);
          if (!hasLoaded.current || serialized === null || serialized !== lastSerialized.current) {
            lastSerialized.current = serialized;
            hasLoaded.current = true;
            storeData(value);
          }
          setError('');
        }
      } catch (e) {
        if (!abort.signal.aborted && scope.current.current(ticket)) {
          setError(e instanceof Error ? e.message : '读取失败，请刷新重试。');
        }
      } finally {
        if (scope.current.current(ticket) && !abort.signal.aborted) {
          setLoading(false);
        }
      }
    })();

    if (!background) {
      manualRefresh.current = exec;
      void exec.finally(() => {
        if (manualRefresh.current === exec) {
          manualRefresh.current = null;
        }
      });
    }
    return exec;
  }, [load]);

  const refresh = useCallback(() => runLoad(false), [runLoad]);

  useEffect(() => {
    hasLoaded.current = false;
    lastSerialized.current = null;
    manualRefresh.current = null;
    storeData(null);
    setError('');
    if (poll > 0) {
      let first = true;
      const stop = startSerialPoll(async () => {
        const background = !first;
        first = false;
        await runLoad(background);
      }, poll);
      return () => {
        stop();
        scope.current.invalidate();
        controller.current?.abort();
        manualRefresh.current = null;
      };
    }
    void runLoad(false);
    return () => {
      scope.current.invalidate();
      controller.current?.abort();
      manualRefresh.current = null;
    };
  }, [runLoad, poll]);

  const setData = useCallback((value: SetStateAction<T | null>) => {
    scope.current.invalidate();
    controller.current?.abort();
    manualRefresh.current = null;
    hasLoaded.current = false;
    lastSerialized.current = null;
    storeData(value);
    setLoading(false);
  }, []);

  return { data, error, loading, refresh, setData };
}

export function useBootstrap() {
  const { readLive } = useAccountApi();
  const load = useCallback((signal: AbortSignal) => readLive<LiveBootstrap>('bootstrap', signal), [readLive]);
  const resource = useResource(load);
  const refresh = useCallback(() => {
    clearLiveCache();
    return resource.refresh();
  }, [resource.refresh]);
  useEffect(() => {
    const reload = () => void refresh();
    window.addEventListener('console-replica-ready', reload);
    window.addEventListener('console-replica-replaced', reload);
    return () => {
      window.removeEventListener('console-replica-ready', reload);
      window.removeEventListener('console-replica-replaced', reload);
    };
  }, [refresh]);
  return { ...resource, refresh };
}

// Use at asynchronous write boundaries as well as reads: account/contact views unmount on scope changes.
export function useAlive() {
  const ref = useRef(true);
  useEffect(() => {
    ref.current = true;
    return () => { ref.current = false; };
  }, []);
  return ref;
}
