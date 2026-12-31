import { useEffect, useRef, useState } from 'react';
import {
  nativeControl,
  nativeRequest,
  nativeErrorMessage,
  type AccountsState,
  type NativeAccount,
  type NativeLoginSessions,
  type LegacyPreview,
} from '../api/accounts';
import { useAlive } from './hooks';
import { Button, Dialog, Field, Icon, Notice } from './ui';
import type { RuntimeState } from './runtime';

export type AccountProps = {
  data: AccountsState | null;
  legacy: LegacyPreview | null;
  accountId: string | null;
  select: (id: string | null) => void;
  refresh: () => Promise<void>;
  error: string;
};

export type DisplayProfile = {
  selfId: string;
  displayName?: string;
  avatarUrl?: string;
};

const loginStateLabels: Record<string, string> = {
  logged_in: '已登录',
  online: '已登录',
  logged_out: '未登录',
  offline: '未登录',
};

export function AccountAvatar({
  profile,
  name,
  large = false,
}: {
  profile?: DisplayProfile | null;
  name?: string;
  large?: boolean;
}) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [profile?.avatarUrl]);

  if (profile?.avatarUrl && !failed) {
    return (
      <img
        className={'wechat-avatar ' + (large ? 'large' : '')}
        src={profile.avatarUrl}
        alt="微信头像"
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
      />
    );
  }
  return (
    <span
      className={'wechat-avatar account-avatar-fallback ' + (large ? 'large' : '')}
      title="微信头像暂不可用"
      aria-label="微信头像暂不可用"
    >
      {name && !name.startsWith('wxid_') ? Array.from(name)[0] : <Icon name="private" />}
    </span>
  );
}

export function AccountMenu({
  data,
  legacy,
  accountId,
  select,
  error,
  state,
  manage,
  manageContacts,
  profile,
  refreshProfile,
}: AccountProps & {
  state: RuntimeState;
  manage: () => void;
  manageContacts: () => void;
  profile: DisplayProfile | null;
  refreshProfile: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [switching, setSwitching] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        root.current?.querySelector<HTMLButtonElement>('button')?.focus();
      }
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  const account = data?.accounts.find(a => a.id === accountId);
  const selfId = accountId ? account?.self_id : legacy?.selfId;
  const actual = profile?.selfId === selfId ? profile : null;
  const name = actual?.displayName || selfId || '选择微信账号';

  return (
    <div className="account-control" ref={root}>
      <button
        type="button"
        className="account-button account-trigger"
        title={selfId}
        aria-label={'当前账号 ' + name}
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls="account-dropdown"
        onClick={() => setOpen(!open)}
      >
        <AccountAvatar profile={actual} name={name} />
        <span id="current-account">{name}</span>
        <Icon name="chevron" />
      </button>

      {open && (
        <div
          className="account-dropdown account-profile-menu"
          id="account-dropdown"
          aria-label="微信账号菜单"
        >
          <div className="account-menu-identity">
            <AccountAvatar profile={actual} name={name} large />
            <strong title={selfId}>{name}</strong>
          </div>
          <dl className="account-menu-status">
            <div>
              <dt>上次心跳：</dt>
              <dd>
                {state.launcher?.heartbeatAt
                  ? new Date(state.launcher.heartbeatAt * 1000).toLocaleTimeString('zh-CN', {
                      hour12: false,
                    })
                  : '—'}
              </dd>
            </div>
            <div>
              <dt>微信监听：</dt>
              <dd>{state.ready ? '已连接' : state.active ? '连接中' : '未连接'}</dd>
            </div>
          </dl>
          <button
            type="button"
            className="account-menu-item"
            onClick={() => {
              setOpen(false);
              manageContacts();
            }}
          >
            <Icon name="contacts" />
            <span>管理联系人</span>
            <Icon name="chevron" />
          </button>
          <button
            type="button"
            className="account-menu-item"
            onClick={() => {
              setOpen(false);
              setSwitching(true);
            }}
          >
            <Icon name="switch" />
            <span>切换账号</span>
            <Icon name="chevron" />
          </button>
          <button
            type="button"
            className="account-menu-item account-menu-logout"
            disabled={!!state.busy || (!state.active && !state.canStart && !state.launcher?.needsCleanup)}
            onClick={() => {
              setOpen(false);
              if (state.active || state.launcher?.needsCleanup) state.setConfirmation('stop');
              else state.start();
            }}
          >
            <Icon name={state.active ? 'stop' : 'play'} />
            <span>{state.active || state.launcher?.needsCleanup ? '停止机器人' : '启动机器人'}</span>
          </button>
          <Notice error={error} retry={() => void refreshProfile()} />
        </div>
      )}

      {switching && (
        <Dialog
          title="切换账号"
          className="profile-dialog account-switch-dialog"
          onClose={() => setSwitching(false)}
          footer={
            <Button
              className="primary"
              icon="contacts"
              onClick={() => {
                setSwitching(false);
                manage();
              }}
            >
              管理微信账号
            </Button>
          }
        >
          <div className="profile-item-list profile-account-list">
            {legacy?.available && (
              <button
                type="button"
                className={'profile-list-row ' + (!accountId ? 'selected' : '')}
                aria-pressed={!accountId}
                onClick={() => {
                  select(null);
                  setSwitching(false);
                }}
              >
                <AccountAvatar
                  profile={actual && actual.selfId === legacy.selfId ? actual : null}
                  name={actual && actual.selfId === legacy.selfId ? actual.displayName : legacy.selfId}
                />
                <span className="profile-row-id">
                  {actual && actual.selfId === legacy.selfId
                    ? actual.displayName || legacy.selfId
                    : legacy.selfId || '本机微信'}
                </span>
                {!accountId && <Icon name="check" />}
              </button>
            )}
            {data?.accounts
              .filter(a => !a.archived_at)
              .map(a => (
                <button
                  type="button"
                  className={'profile-list-row ' + (accountId === a.id ? 'selected' : '')}
                  key={a.id}
                  aria-pressed={accountId === a.id}
                  onClick={() => {
                    select(a.id);
                    setSwitching(false);
                  }}
                >
                  <AccountAvatar
                    profile={actual && actual.selfId === a.self_id ? actual : null}
                    name={a.name}
                  />
                  <span className="profile-row-id">
                    {actual && actual.selfId === a.self_id
                      ? actual.displayName || a.self_id
                      : a.name || a.self_id}
                  </span>
                  {accountId === a.id && <Icon name="check" />}
                </button>
              ))}
          </div>
        </Dialog>
      )}
    </div>
  );
}

export function AccountManager({ data, legacy, accountId, select, refresh, error }: AccountProps) {
  const alive = useAlive();
  const [editing, setEditing] = useState<NativeAccount | 'new' | null>(null);
  const [name, setName] = useState('');
  const [selfId, setSelfId] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [sessions, setSessions] = useState<NativeLoginSessions | null>(null);
  const [archive, setArchive] = useState<NativeAccount | null>(null);
  const [importing, setImporting] = useState(false);
  const [showArchived, setShowArchived] = useState(false);

  const perform = async (payload: object, done?: (r: { account?: NativeAccount }) => void) => {
    setBusy(true);
    setFailure('');
    try {
      const result = await nativeControl<{ account?: NativeAccount }>(payload);
      if (alive.current) {
        await refresh();
        done?.(result);
      }
    } catch (e) {
      if (alive.current) setFailure((e as Error).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const detect = async () => {
    setBusy(true);
    setFailure('');
    try {
      const result = await nativeRequest<NativeLoginSessions>('login-sessions');
      if (alive.current) setSessions(result);
    } catch (e) {
      if (alive.current) setFailure((e as Error).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  return (
    <section className="refined-contacts production-accounts">
      <div className="folio-toolbar">
        <h2>微信账号</h2>
        <div className="actions">
          <Button disabled={busy} onClick={() => void detect()}>
            检测已登录微信
          </Button>
          <Button
            disabled={busy}
            onClick={() => {
              setName('');
              setSelfId('');
              setEditing('new');
            }}
          >
            登记账号
          </Button>
          <Button onClick={() => setShowArchived(!showArchived)}>
            {showArchived ? '使用中' : '归档'}
          </Button>
          <Button icon="refresh" onClick={() => void refresh()}>
            刷新
          </Button>
        </div>
      </div>

      <Notice error={failure || error} />

      <div className="production-account-card">
        <div>
          <h3>{legacy?.selfId || '本机微信'}</h3>
          <p>{legacy?.selfId || '原有配置'}</p>
        </div>
        <div className="actions">
          <Button className={accountId === null ? 'primary' : ''} onClick={() => select(null)}>
            使用原有配置
          </Button>
          <Button disabled={!legacy?.importable || busy} onClick={() => setImporting(true)}>
            导入为独立账号
          </Button>
        </div>
      </div>

      {data?.accounts
        .filter(a => !!a.archived_at === showArchived)
        .map(a => (
          <div className="production-account-card" key={a.id}>
            <div>
              <h3>{a.name || a.self_id}</h3>
              <p>{a.self_id}</p>
              <span className="badge">{loginStateLabels[a.login_state] || '登录状态未知'}</span>
            </div>
            <div className="actions">
              {a.archived_at ? (
                <Button
                  disabled={busy}
                  onClick={() => void perform({ op: 'register_account', selfId: a.self_id, name: a.name })}
                >
                  恢复账号
                </Button>
              ) : (
                <>
                  <Button className={accountId === a.id ? 'primary' : ''} onClick={() => select(a.id)}>
                    选择
                  </Button>
                  <Button
                    onClick={() => {
                      setName(a.name);
                      setEditing(a);
                    }}
                  >
                    重命名
                  </Button>
                  <Button
                    disabled={busy || (data.runtime.account_id === a.id && data.runtime.state !== 'stopped')}
                    onClick={() => setArchive(a)}
                  >
                    归档
                  </Button>
                </>
              )}
            </div>
          </div>
        ))}

      {sessions && (
        <Dialog title="已登录微信" onClose={() => setSessions(null)}>
          <Notice error={sessions.reason ? nativeErrorMessage(sessions.reason) : ''} />
          {!sessions.sessions.length && <p>未发现已登录微信</p>}
          {sessions.sessions.map(s => (
            <div className="production-account-card" key={s.self_id}>
              <div>
                <strong>{s.display_name || s.self_id}</strong>
                <p>{s.self_id}</p>
              </div>
              <Button
                disabled={busy}
                onClick={() => {
                  if (s.registered_account_id) {
                    select(s.registered_account_id);
                    setSessions(null);
                  } else {
                    setSelfId(s.self_id);
                    setName(s.display_name || '');
                    setSessions(null);
                    setEditing('new');
                  }
                }}
              >
                {s.registered_account_id ? '选择' : '登记'}
              </Button>
            </div>
          ))}
        </Dialog>
      )}

      {editing && (
        <Dialog
          title={editing === 'new' ? '登记微信账号' : '重命名账号'}
          busy={busy}
          onClose={() => setEditing(null)}
          onSubmit={() =>
            perform(
              {
                op: editing === 'new' ? 'register_account' : 'rename_account',
                ...(editing === 'new' ? { selfId: selfId.trim() } : { accountId: editing.id }),
                name: name.trim(),
              },
              r => {
                setEditing(null);
                if (r.account) select(r.account.id);
              },
            )
          }
        >
          <Notice error={failure} />
          {editing === 'new' && (
            <Field label="微信内部 ID">
              <input required value={selfId} onChange={e => setSelfId(e.target.value)} />
            </Field>
          )}
          <Field label="显示名称">
            <input required maxLength={200} value={name} onChange={e => setName(e.target.value)} />
          </Field>
        </Dialog>
      )}

      {archive && (
        <Dialog
          title={'归档 ' + archive.name + '？'}
          busy={busy}
          submit="归档"
          onClose={() => setArchive(null)}
          onSubmit={() =>
            perform({ op: 'archive_account', accountId: archive.id }, () => {
              if (accountId === archive.id) select(null);
              setArchive(null);
            })
          }
        >
          <p>保留账号历史与配置。</p>
          <Notice error={failure} />
        </Dialog>
      )}

      {importing && (
        <Dialog
          title="导入已有微信账号？"
          busy={busy}
          submit="确认导入"
          onClose={() => setImporting(false)}
          onSubmit={() =>
            perform({ op: 'import_legacy', confirmed: true }, r => {
              setImporting(false);
              if (r.account) select(r.account.id);
            })
          }
        >
          <p>将原有数据导入独立账号。继续使用原有配置无需导入；导入前须停止机器人。</p>
          <Notice error={failure} />
        </Dialog>
      )}
    </section>
  );
}
