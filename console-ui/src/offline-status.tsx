import { useEffect, useState } from 'react';
import { useAccountApi } from './api/account-scope';
import { parseJsonSafe } from './api/http';
import { clearLiveCache, type OfflineState } from './api/live-data';
import { scopedReadUrl } from './api/scoped-url';
import { startSerialPoll, useAlive } from './production/hooks';
import { Button, Dialog, Notice, useFeedback } from './production/ui';

export function OfflineStatus() {
  const { accountId, writeControl } = useAccountApi();
  const alive = useAlive();
  const [state, setState] = useState<OfflineState | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmRecover, setConfirmRecover] = useState(false);
  const [recoverError, setRecoverError] = useState('');
  const feedback = useFeedback();

  useEffect(() => {
    let active = true;
    let previous: OfflineState | null = null;

    const update = (next: OfflineState) => {
      if (!active) return;
      if (next.available && (!previous?.available || (previous.pending > 0 && !next.pending))) {
        clearLiveCache();
        window.dispatchEvent(new Event('console-replica-ready'));
      }
      previous = next;
      setState(next);
    };

    const onStatusEvent = (value: Event) => {
      const detail = (value as CustomEvent<OfflineState & { accountId?: string | null }>).detail;
      if ((detail.accountId || null) === accountId) update(detail);
    };

    const load = async () => {
      try {
        const response = await fetch(scopedReadUrl('/api/offline', accountId), {
          headers: { 'X-Console-Read': '1' },
          signal: AbortSignal.timeout(5000),
        });
        if (response.ok) {
          const parsed = await parseJsonSafe<OfflineState>(response);
          if (parsed) update(parsed);
        }
      } catch (err) {
        if (!(err instanceof DOMException && err.name === 'AbortError')) {
          console.warn('[AstraChat] Offline status check failed:', err);
        }
      }
    };

    window.addEventListener('console-offline-status', onStatusEvent);
    const stopPoll = startSerialPoll(load, 2000);
    return () => {
      active = false;
      stopPoll();
      window.removeEventListener('console-offline-status', onStatusEvent);
    };
  }, [accountId]);

  const recover = async () => {
    setBusy(true);
    setRecoverError('');
    try {
      const next = await writeControl<OfflineState>({ action: 'use_runtime', confirm: true }, 'offline');
      if (!alive.current) return;
      setState(next);
      setConfirmRecover(false);
      clearLiveCache();
      window.dispatchEvent(new Event('console-replica-replaced'));
      feedback('已归档本地修改并重新读取服务端配置', 'success');
    } catch (e) {
      if (!alive.current) return;
      const msg = e instanceof Error ? e.message : '重新读取失败，请稍后重试。';
      setRecoverError(msg);
      feedback(msg, 'error');
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const download = async () => {
    try {
      const data = await writeControl({ action: 'export' }, 'offline');
      if (!alive.current) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
      const a = document.createElement('a');
      a.href = url;
      a.download = 'AstraChat-本地修改.json';
      a.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      if (alive.current) {
        feedback(e instanceof Error ? e.message : '导出失败，请稍后重试。', 'error');
      }
    }
  };

  // Successful saves have a single transient toast on the page that initiated
  // them. Internal replica/queue state does not belong in everyday navigation.
  if (!state?.error && !(state?.pending && state.runtimeNeedsRestart)) return null;

  if (state.pending && state.runtimeNeedsRestart) {
    return (
      <div className="storage-alert is-info" role="status">
        <span>配置已保存在本机，重启机器人后生效</span>
      </div>
    );
  }

  const error =
    state.error === 'sync_uncertain'
      ? '上次保存结果尚未确认，请先核对配置'
      : state.error === 'revision_conflict'
        ? '配置已变化，本地修改已保留'
        : '保存未完成，本地修改已保留';

  return (
    <>
      <div className="storage-alert is-warning" role="alert">
        <span>{error}</span>
        <div className="storage-alert-actions">
          <Button disabled={busy} onClick={() => void download()}>
            导出修改
          </Button>
          <Button
            disabled={busy}
            onClick={() => {
              setRecoverError('');
              setConfirmRecover(true);
            }}
          >
            {busy ? '正在处理…' : '重新读取'}
          </Button>
        </div>
      </div>
      {confirmRecover && (
        <Dialog
          title="重新读取服务端数据？"
          submit="归档并重新读取"
          busy={busy}
          onClose={() => setConfirmRecover(false)}
          onSubmit={recover}
        >
          <p className="dialog-note">
            本地修改会先完整归档，再使用服务端版本。尚未应用的修改不会继续自动提交。
          </p>
          <Notice error={recoverError} />
        </Dialog>
      )}
    </>
  );
}
