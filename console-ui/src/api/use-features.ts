import { useCallback, useEffect, useRef, useState } from "react";
import { useAccountApi } from "./account-scope";
import type { Features } from "./feature-types";

export function useFeatures({ poll = false, active = true } = {}) {
  const { writeControl } = useAccountApi();
  const [data, setData] = useState<Features | null>(null);
  const [error, setError] = useState("");
  const lifecycle = useRef({ mounted: false, generation: 0 });

  useEffect(() => {
    lifecycle.current.mounted = true;
    return () => {
      lifecycle.current.mounted = false;
      lifecycle.current.generation++;
    };
  }, []);

  const refresh = useCallback(async () => {
    const generation = lifecycle.current.generation;
    const current = () =>
      lifecycle.current.mounted && lifecycle.current.generation === generation;
    try {
      const value = await writeControl<Features>({ op: "features" });
      if (current()) {
        setData(value);
        setError("");
      }
    } catch (e) {
      if (current()) setError((e as Error).message);
    }
  }, [writeControl]);

  useEffect(() => {
    if (!active) return;
    let disposed = false;
    let timer: number | undefined;
    const load = async () => {
      await refresh();
      if (!disposed && poll) timer = window.setTimeout(load, 10000);
    };
    void load();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
    };
  }, [active, poll, refresh]);

  return { data, setData, error, refresh };
}
