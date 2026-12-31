import { useCallback, useEffect, useId, useState } from 'react';
import { useAccountApi } from '../api/account-scope';
import { nativeErrorMessage } from '../api/accounts';
import { detectContacts, readContacts, writeContact, type ContactChange, type ContactDetection, type Contacts } from './contacts';
import { contactKey, directoryContacts, resultFeedback, resultNotice, type Contact } from './model';
import { useAlive, useResource } from './hooks';
import type { LiveSession } from '../api/live-data';
import { useFeedback, Button, Dialog, Field, Icon, Notice, Switch } from './ui';
import './context-fidelity.css';

export function useDirectory(sessions: LiveSession[], readOnly = false) {
  const { accountId } = useAccountApi();
  const load = useCallback((signal: AbortSignal) => readContacts(accountId, signal), [accountId]);
  const resource = useResource(load);
  const alive = useAlive();
  const [busy, setBusy] = useState(false);
  const [detecting, setDetecting] = useState(false);
  const [detectedData, setDetectedData] = useState<Contacts | null>(null);
  const [detectionNote, setDetectionNote] = useState('');
  const setNotice = useFeedback();
  const [writeError, setWriteError] = useState('');
  useEffect(() => { setDetectedData(null); setDetectionNote(''); }, [accountId, resource.data]);
  const activeData = detectedData || resource.data;
  const error = resource.error || (activeData?.application === 'configuration_conflict' ? '联系人配置不一致，请先检查运行配置' : '');
  const detect = async () => {
    if (busy || detecting) return false;
    setDetecting(true);
    setWriteError('');
    setDetectionNote('');
    try {
      const result = await detectContacts(accountId);
      if (alive.current) {
        setDetectedData(result);
        const info: ContactDetection | undefined = result.detection;
        if (info?.reason) {
          setWriteError(nativeErrorMessage(info.reason));
        } else if (info?.scanned) {
          const msg = info.found > 0
            ? `已从微信检测到 ${info.found} 个联系人与群聊，可在下方「未添加」中勾选`
            : '已扫描微信内存，暂未发现新的联系人或群聊';
          setDetectionNote(msg);
          setNotice(msg, info.found > 0 ? 'success' : undefined);
        }
      }
      return true;
    } catch (failure) {
      if (alive.current) setWriteError((failure as Error).message);
      return false;
    } finally {
      if (alive.current) setDetecting(false);
    }
  };
  const change = async (payload: ContactChange) => {
    if (busy || readOnly || error || !activeData) return false;
    setBusy(true);
    setWriteError('');
    setNotice('');
    try {
      const result = await writeContact(accountId, payload);
      if (alive.current) {
        if (result.saved === false) setWriteError(resultNotice(result));
        else {
          const feedback = resultFeedback(result);
          setNotice(feedback.text, feedback.tone);
        }
        await resource.refresh();
      }
      return result.saved !== false;
    } catch (failure) {
      if (alive.current) setWriteError((failure as Error).message);
      return false;
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  return {
    ...resource, data: activeData, error, readOnly,
    contacts: directoryContacts(activeData?.contacts || [], sessions),
    discovered: activeData?.discovered || [], change, detect, detecting, detectionNote, busy, writeError,
  };
}
export type DirectoryState = ReturnType<typeof useDirectory>;

export function ContactDirectory({ directory, selected, select, collapsed, manageContactsRequest = 0, onManageContactsHandled }: {
  directory: DirectoryState; selected: Contact | null; select: (contact: Contact) => void; collapsed: boolean; manageContactsRequest?: number; onManageContactsHandled?: () => void;
}) {
  const [mode, setMode] = useState<'view' | 'listen' | 'delete'>('view');
  const [folded, setFolded] = useState<string[]>([]);
  const [manage, setManage] = useState(false);
  useEffect(() => {
    if (manageContactsRequest > 0) {
      setManage(true);
      onManageContactsHandled?.();
    }
  }, [manageContactsRequest, onManageContactsHandled]);
  const [remove, setRemove] = useState<Contact | null>(null);
  const counts = new Map<string, number>();
  directory.contacts.forEach(contact => counts.set(contact.name, (counts.get(contact.name) || 0) + 1));
  const locked = directory.busy || directory.readOnly || !!directory.error || !directory.data;

  return <>
    <aside className="cx-directory context-directory" id="cx-directory" data-mode={mode} aria-label="通讯录" inert={collapsed}>
      <div className="cx-directory-heading"><h2><Icon name="directory" />通讯录</h2></div>
      <div className="cx-directory-body" id="cx-directory-body" aria-hidden={collapsed}>
        <div className="cx-directory-groups">
          {(['private', 'group'] as const).map(kind => {
            const rows = directory.contacts.filter(contact => contact.kind === kind);
            const closed = folded.includes(kind);
            return <section className={'cx-directory-group ' + (closed ? 'is-collapsed' : '')} data-kind={kind} data-collapsed={closed} key={kind}>
              <button type="button" className="cx-directory-group-heading" aria-expanded={!closed} aria-controls={'directory-' + kind} onClick={() => setFolded(value => closed ? value.filter(item => item !== kind) : [...value, kind])}>
                <span>{kind === 'private' ? '私信' : '群聊'}</span><Icon name="chevron" />
              </button>
              <div className="cx-directory-collapse" id={'directory-' + kind} aria-hidden={closed} inert={closed}>
                <div className="cx-directory-group-inner"><div className="cx-directory-list">
                  {rows.map(contact => {
                    const current = !!selected && contactKey(contact) === contactKey(selected);
                    const duplicate = (counts.get(contact.name) || 0) > 1;
                    const status = contact.enabled ? '监听与回复已启用' : '监听与回复已停用';
                    return <div key={contactKey(contact)} className={'cx-directory-row ' + (current ? 'is-current' : '')} data-duplicate-name={duplicate}>
                      <button type="button" className="cx-directory-select" title={contact.peerId} aria-label={contact.name + ' ' + contact.peerId} aria-pressed={current} onClick={() => select(contact)}>
                        <span className="cx-avatar cx-avatar-fallback" aria-hidden="true"><Icon name={kind === 'group' ? 'avatarGroup' : 'avatarPrivate'} /></span>
                        <span className="cx-directory-identity"><strong>{contact.name || contact.peerId}</strong><small hidden={!duplicate && !!contact.registered}>{duplicate ? contact.peerId : '历史会话'}</small></span>
                        <span className="cx-directory-status" data-enabled={contact.enabled} role="img" aria-label={status} title={status} />
                      </button>
                      <div className="cx-directory-row-actions">
                        <Switch className="cx-directory-switch" label={contact.name + '的监听与回复'} checked={contact.enabled} disabled={mode !== 'listen' || locked || !contact.registered} onChange={enabled => void directory.change({ op: 'update', peerId: contact.peerId, kind, enabled })} />
                        <button type="button" className="cx-directory-delete" disabled={mode !== 'delete' || locked || !contact.registered} aria-label={'删除 ' + contact.name} title="删除联系人" onClick={() => setRemove(contact)}><Icon name="delete" /></button>
                      </div>
                    </div>;
                  })}
                  {!rows.length && <div className="cx-directory-group-empty">{directory.loading ? '读取中…' : '暂无' + (kind === 'private' ? '私信' : '群聊')}</div>}
                </div></div>
              </div>
            </section>;
          })}
        </div>
        <div className="cx-directory-toolbar" role="group" aria-label="通讯录操作">
          <button type="button" aria-label="编辑监听与回复" title="编辑监听与回复" aria-pressed={mode === 'listen'} onClick={() => setMode(mode === 'listen' ? 'view' : 'listen')}><Icon name="settings" /></button>
          <button type="button" aria-label="删除联系人" title="删除联系人" aria-pressed={mode === 'delete'} onClick={() => setMode(mode === 'delete' ? 'view' : 'delete')}><Icon name="delete" /></button>
          <button type="button" aria-label="管理联系人" title="管理联系人" onClick={() => setManage(true)}><Icon name="plus" /></button>
          <button type="button" aria-label="刷新通讯录" title="刷新通讯录" disabled={directory.loading || directory.busy} onClick={() => void directory.refresh()}><Icon name="refresh" /></button>
        </div>
      </div>
    </aside>
    {manage && <ContactManager directory={directory} close={() => setManage(false)} />}
    {remove && <RemoveContact directory={directory} contact={remove} close={() => setRemove(null)} />}
  </>;
}

function RemoveContact({ directory, contact, close }: { directory: DirectoryState; contact: Contact; close: () => void }) {
  return <Dialog className="context-fidelity-dialog context-contact-confirm" title="删除联系人" busy={directory.busy} submit="删除" onClose={close} onSubmit={async () => {
    if (await directory.change({ op: 'remove', peerId: contact.peerId, kind: contact.kind })) close();
  }}>
    <p>删除 <strong>{contact.peerId}</strong>？</p>
    <p className="dialog-note">停止此对象响应，历史记录保留。</p>
    <Notice error={directory.writeError || directory.error} />
  </Dialog>;
}

function ContactManager({ directory, close }: { directory: DirectoryState; close: () => void }) {
  const choicesId = useId();
  const [query, setQuery] = useState('');
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState<Contact | 'new' | null>(null);
  const [adding, setAdding] = useState<Contact | null>(null);
  const [removing, setRemoving] = useState<Contact | null>(null);
  const [name, setName] = useState('');
  const [peerId, setPeerId] = useState('');
  const [kind, setKind] = useState<'private' | 'group'>('private');
  const locked = directory.busy || directory.readOnly || !!directory.error || !directory.data;
  const registered = directory.contacts.filter(contact => contact.registered);
  const registeredKeys = new Set(registered.map(contactKey));
  const matches = (contact: Contact) => (contact.name + ' ' + contact.peerId).toLowerCase().includes(query.trim().toLowerCase());
  const added = registered.filter(matches);
  const available = directory.discovered.filter(contact => !registeredKeys.has(contactKey(contact)) && matches(contact));
  const edit = (contact: Contact | 'new') => {
    setEditing(contact);
    setName(contact === 'new' ? '' : contact.name);
    setPeerId(contact === 'new' ? '' : contact.peerId);
    setKind(contact === 'new' ? 'private' : contact.kind);
  };
  const avatar = (contact: Contact) => <span className={'profile-peer-avatar ' + (contact.kind === 'group' ? 'group' : '')} aria-hidden="true">{Array.from(contact.name || contact.peerId)[0]}</span>;

  return <>
    <Dialog className="context-contact-manager profile-dialog contact-manager-dialog" bodyClassName="profile-dialog-body" title="管理联系人" busy={directory.busy} onClose={close}>
      <div className="profile-manager-toolbar">
        <input type="search" aria-label="搜索联系人" placeholder="搜索名称或 ID" value={query} autoComplete="off" onChange={event => { setQuery(event.target.value); if (event.target.value.trim()) setExpanded(true); }} />
        <Button icon="plus" disabled={locked} onClick={() => edit('new')}>添加</Button>
        <Button disabled={directory.loading || directory.busy || directory.detecting} onClick={() => { setExpanded(true); void directory.detect(); }}>检测</Button>
      </div>
      {(directory.loading || directory.detecting) && <div className="profile-manager-detection" role="status"><span className="profile-detection-spinner" aria-hidden="true" /><span>{directory.detecting ? '正在只读检测微信联系人…' : '正在读取…'}</span></div>}
      <Notice error={directory.writeError || directory.error} />
      {directory.detectionNote && !directory.writeError && <Notice>{directory.detectionNote}</Notice>}
      
      <section className="profile-contact-group">
        <h3 className="profile-group-title">已添加</h3>
        <div className="profile-item-list profile-added-list" aria-label="已添加联系人">
          {added.map(contact => <div className="profile-list-row" key={contactKey(contact)}>
            {avatar(contact)}
            <button type="button" className="profile-row-id context-contact-identity" disabled={locked} title={contact.peerId} aria-label={'编辑 ' + (contact.name || contact.peerId) + ' 的备注'} onClick={() => edit(contact)}>
              {contact.name && contact.name !== contact.peerId ? `${contact.name} (${contact.peerId})` : contact.peerId}
            </button>
            <button type="button" className="account-icon profile-contact-delete" disabled={locked} aria-label={'删除 ' + contact.name + ' ' + contact.peerId} title="删除联系人" onClick={() => setRemoving(contact)}><Icon name="delete" /></button>
          </div>)}
          {!added.length && (registered.length || query.trim() ? <div className="profile-list-empty">没有匹配的联系人</div> : <Button className="profile-expand-choice" onClick={() => setExpanded(true)}>展开选择</Button>)}
        </div>
      </section>
      <section className={'profile-contact-group ' + (expanded ? 'expanded' : '')}>
        <button type="button" className="profile-group-heading" aria-expanded={expanded} aria-controls={choicesId} onClick={() => setExpanded(!expanded)}><span>未添加（{available.length}）</span><Icon name="chevron" /></button>
        <div className="profile-group-collapse" id={choicesId} aria-hidden={!expanded} inert={!expanded}>
          <div className="profile-group-inner"><div className="profile-item-list profile-unadded-list" aria-label="未添加联系人">
            {available.map(contact => <button type="button" className="profile-list-row" key={contactKey(contact)} disabled={locked} aria-label={'添加 ' + contact.name + ' ' + contact.peerId} onClick={() => setAdding(contact)}>
              {avatar(contact)}<span className="profile-row-id" title={contact.peerId}>{contact.name && contact.name !== contact.peerId ? `${contact.name} (${contact.peerId})` : contact.peerId}</span><Icon name="plus" />
            </button>)}
            {!available.length && <div className="profile-list-empty">{query.trim() ? '没有匹配的联系人' : '暂无未添加联系人，可点击上方「检测」从已登录微信读取'}</div>}
          </div><Button className="context-manual-contact" icon="plus" disabled={locked} onClick={() => edit('new')}>手动添加</Button></div>
        </div>
      </section>
    </Dialog>
    {adding && <Dialog className="context-fidelity-dialog context-contact-confirm" title="添加联系人" busy={directory.busy} submit="添加" onClose={() => setAdding(null)} onSubmit={async () => {
      if (await directory.change({ op: 'register', peerId: adding.peerId, kind: adding.kind, name: adding.name, enabled: false })) setAdding(null);
    }}><p>添加 <strong>{adding.name && adding.name !== adding.peerId ? `${adding.name} (${adding.peerId})` : adding.peerId}</strong>？</p><Notice error={directory.writeError || directory.error} /></Dialog>}
    {removing && <RemoveContact directory={directory} contact={removing} close={() => setRemoving(null)} />}
    {editing && <Dialog className="context-fidelity-dialog context-contact-editor" title={editing === 'new' ? '添加联系人' : '编辑备注'} busy={directory.busy} onClose={() => setEditing(null)} onSubmit={async () => {
      const trimmedId = peerId.trim();
      if (!trimmedId) return;
      const inferredKind = editing === 'new' && trimmedId.endsWith('@chatroom') ? 'group' : kind;
      const success = await directory.change({ op: editing === 'new' || !editing.registered ? 'register' : 'update', peerId: trimmedId, kind: inferredKind, name: name.trim(), ...(editing === 'new' || !editing.registered ? { enabled: false } : {}) });
      if (success) setEditing(null);
    }}>
      <Notice error={directory.writeError || directory.error} />
      <Field label="名称 / 备注"><input value={name} maxLength={200} disabled={locked} onChange={event => setName(event.target.value)} /></Field>
      {editing === 'new' && <Field label="类型"><select value={kind} disabled={locked} onChange={event => setKind(event.target.value as typeof kind)}><option value="private">联系人</option><option value="group">群聊</option></select></Field>}
      <Field label="微信内部 ID"><input required value={peerId} placeholder={kind === 'group' ? '例如 1234567890@chatroom' : '例如 wxid_xxxxxxxx'} disabled={editing !== 'new' || locked} onChange={event => {
        const val = event.target.value;
        setPeerId(val);
        if (editing === 'new' && val.trim().endsWith('@chatroom')) setKind('group');
      }} /></Field>
    </Dialog>}
  </>;
}

