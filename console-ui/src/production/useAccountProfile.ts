import { useCallback, useEffect, useRef, useState } from 'react';
import { nativeRequest, type NativeLoginSessions } from '../api/accounts';
import { useAlive } from './hooks';
import { RequestScope } from './model';

export type AccountProfile = {
  selfId: string;
  displayName?: string;
  // Omitted until an identity-bound, local-only avatar provider is supported.
  avatarUrl?: string;
};
export type AccountProfileState = {
  profile: AccountProfile | null;
  error: string;
  refresh: () => Promise<void>;
};
type ProfileSnapshot = {
  selfId: string;
  profile: AccountProfile | null;
  error: string;
};
const READ_ERROR = '暂时无法读取微信账号资料，请稍后重试。';

// Share only concurrent user-requested reads, not a persistent profile cache.
// Cancelling one consumer must not cancel the other consumers' read.
let pendingSessions: Promise<NativeLoginSessions> | null = null;
function readSessions() {
  if (!pendingSessions) {
    pendingSessions = nativeRequest<NativeLoginSessions>('login-sessions').finally(() => {
      pendingSessions = null;
    });
  }
  return pendingSessions;
}

/** Mounting/selecting only resets state. Call refresh from an explicit user action. */
export function useAccountProfile(selfId: string | undefined): AccountProfileState {
  const [snapshot, setSnapshot] = useState<ProfileSnapshot | null>(null);
  const scope = useRef(new RequestScope());
  const alive = useAlive();
  useEffect(() => {
    scope.current.invalidate();
    setSnapshot(null);
    return () => scope.current.invalidate();
  }, [selfId]);

  const refresh = useCallback(async () => {
    if (!selfId || !alive.current) return;
    const ticket = scope.current.begin();
    setSnapshot({ selfId, profile: null, error: '' });
    try {
      const report = await readSessions();
      if (!alive.current || !scope.current.current(ticket)) return;
      if (!report || !Array.isArray(report.sessions)) {
        setSnapshot({ selfId, profile: null, error: READ_ERROR });
        return;
      }
      // Never infer identity from the first session, a PID, a registry ID or a
      // similar nickname. Duplicate exact matches are also ambiguous.
      const matches = report.sessions.filter(session => session?.self_id === selfId);
      if (matches.length !== 1) {
        setSnapshot({ selfId, profile: null, error: matches.length > 1
          ? '检测到多个相同账号的登录会话，暂不显示资料。'
          : '所选微信账号尚未登录，或当前无法读取其资料。' });
        return;
      }
      const rawName = matches[0].display_name;
      const cleanedName = typeof rawName === 'string'
        ? Array.from(rawName.replace(/[\u0000-\u001f\u007f]/gu, '').trim()).slice(0, 64).join('')
        : '';
      setSnapshot({
        selfId,
        profile: { selfId, ...(cleanedName ? { displayName: cleanedName } : {}) },
        error: '',
      });
    } catch (err) {
      console.warn('[AstraChat] Failed to read account profile:', err);
      if (alive.current && scope.current.current(ticket)) {
        setSnapshot({ selfId, profile: null, error: READ_ERROR });
      }
    }
  }, [selfId, alive]);

  // Hide the previous selection synchronously, before effect cleanup; late
  // responses are additionally rejected by the request ticket above.
  const current = snapshot?.selfId === selfId ? snapshot : null;
  return { profile: current?.profile ?? null, error: current?.error ?? '', refresh };
}
