import { createContext, useContext, useMemo } from "react";
import { readLive, writeControl } from "./live-data";

export const AccountScope = createContext<string | null>(null);

// Bind requests to the component's account, including callbacks in open dialogs.
export function useAccountApi() {
  const accountId = useContext(AccountScope);
  return useMemo(() => ({
    accountId,
    writeControl: <T = Record<string, unknown>>(payload: object, endpoint = "control") =>
      writeControl<T>(payload, endpoint, accountId),
    readLive: <T,>(path: string, signal: AbortSignal) => readLive<T>(path, signal, accountId),
  }), [accountId]);
}
