import { useAccountApi } from "./api/account-scope";
import { scopedReadUrl } from "./api/scoped-url";
import { useEffect, useState } from 'react';
import { Alert, App, Button, Space } from 'antd';
import { clearLiveCache, type OfflineState } from './api/live-data';

export function OfflineStatus() {
  const { accountId, writeControl } = useAccountApi();
  const [state, setState] = useState<OfflineState | null>(null);
  const [busy, setBusy] = useState(false);
  const { modal, message } = App.useApp();
  useEffect(() => {
    let active = true, timer: number;
    let previous: OfflineState | null = null;
    const update = (next: OfflineState) => {
      if (!active) return;
      if (next.available && (!previous?.available || (previous.pending > 0 && !next.pending))) {
        clearLiveCache();
        window.dispatchEvent(new Event('console-replica-ready'));
      }
      previous = next; setState(next);
    };
    const event = (value: Event) => { const detail = (value as CustomEvent<OfflineState & { accountId?: string | null }>).detail; if ((detail.accountId || null) === accountId) update(detail); };
    const load = async () => {
      try {
        const r = await fetch(scopedReadUrl('/api/offline', accountId), { headers: { 'X-Console-Read': '1' }, signal: AbortSignal.timeout(5000) });
        if (r.ok) update(await r.json());
      } catch { /* The current page retains its own connection feedback. */ }
      if (active) timer = window.setTimeout(load, 2000);
    };
    window.addEventListener('console-offline-status', event);
    void load();
    return () => { active = false; window.clearTimeout(timer); window.removeEventListener('console-offline-status', event); };
  }, [accountId]);
  const recover = () => modal.confirm({ title: '重新读取服务端数据？', content: '本地修改会先完整归档，再使用服务端版本。尚未应用的修改不会继续自动提交。', okText: '归档并重新读取', cancelText: '取消', onOk: async () => {
    setBusy(true);
    try {
      setState(await writeControl<OfflineState>({ action: 'use_runtime', confirm: true }, 'offline'));
      clearLiveCache(); window.dispatchEvent(new Event('console-replica-replaced'));
    } catch (e) { message.error((e as Error).message); throw e; }
    finally { setBusy(false); }
  } });
  const download = async () => {
    try {
      const data = await writeControl({ action: 'export' }, 'offline');
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
      const a = document.createElement('a'); a.href = url; a.download = 'AstraChat-本地修改.json'; a.click(); URL.revokeObjectURL(url);
    } catch (e) { message.error((e as Error).message); }
  };
  // Successful saves have a single transient toast on the page that initiated
  // them. Internal replica/queue state does not belong in everyday navigation.
  if (!state?.error && !(state?.pending && state.runtimeNeedsRestart)) return null;
  if (state.pending && state.runtimeNeedsRestart) return <Alert className="storage-alert" type="info" showIcon message="配置已保存在本机，重启机器人后生效" />;
  const error = state.error === 'sync_uncertain' ? '上次保存结果尚未确认，请先核对配置' :
    state.error === 'revision_conflict' ? '配置已变化，本地修改已保留' : '保存未完成，本地修改已保留';
  return <Alert className="storage-alert" type="warning" showIcon message={error} action={<Space><Button onClick={download}>导出修改</Button><Button loading={busy} onClick={recover}>重新读取</Button></Space>} />;
}
