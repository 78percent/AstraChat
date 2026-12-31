import { useCallback, useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useAccountApi } from '../api/account-scope';
import { assetUrl } from '../api/http';
import { clearLiveCache, mergeOlder, type LiveBootstrap, type LiveDetail, type LiveSession } from '../api/live-data';
import { memoryAction } from './conversation';
import { useAlive, useResource } from './hooks';
import { ContactDirectory, useDirectory } from './ContactDirectory';
import { contactKey, resultFeedback, resultNotice, sessionForContact, type Contact, type Page } from './model';
import { useFeedback, Empty, Icon, Notice } from './ui';
import { ContextHistory, CoreMemory, ContextOperations, MemoryWorkspace } from './Memory';
import { Worldbook } from './Worldbook';
import './context-fidelity.css';

// React counterpart of reading-controls.js; values remain the actual scoped API IDs.
export function ReadingSelect({ label, choices, value, onChange, disabled = false, className = '' }: {
  label: string; choices: readonly (readonly [string, string])[]; value: string;
  onChange: (value: string) => void; disabled?: boolean; className?: string;
}) {
  const id = useId();
  const ref = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  const current = choices.find(([key]) => key === value);
  const unavailable = disabled || !choices.length;
  const close = (focus = false) => {
    setOpen(false);
    if (focus) ref.current?.querySelector<HTMLElement>('summary')?.focus();
  };
  useEffect(() => { if (unavailable) setOpen(false); }, [unavailable]);
  useEffect(() => {
    if (!open) return;
    const picker = ref.current;
    picker?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !picker?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  const keyDown = (event: KeyboardEvent<HTMLDetailsElement>) => {
    if (event.key === 'Escape' && open) { event.preventDefault(); event.stopPropagation(); close(true); return; }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key) || unavailable) return;
    event.preventDefault();
    if (!open) { setOpen(true); return; }
    const options = Array.from(ref.current?.querySelectorAll<HTMLButtonElement>('[role="option"]') || []);
    if (!options.length) return;
    const index = options.indexOf(document.activeElement as HTMLButtonElement);
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1 : (index + (event.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length;
    options[next]?.focus();
  };
  return <details ref={ref} className={'reading-select context-reading-select ' + className} open={open} onToggle={event => setOpen(!unavailable && event.currentTarget.open)} onKeyDown={keyDown} onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) close();
  }}>
    <summary id={id + '-trigger'} aria-label={label + '：' + (current?.[1] || value || '暂无可选项')} aria-haspopup="listbox" aria-expanded={open} aria-controls={id + '-options'} aria-disabled={unavailable} onClick={event => { if (unavailable) event.preventDefault(); }}>
      <span>{current?.[1] || value || '暂无可选项'}</span><Icon name="chevron" />
    </summary>
    <div className="reading-select-options" id={id + '-options'} role="listbox" aria-label={label}>
      {choices.map(([key, text]) => <button key={key} type="button" role="option" tabIndex={-1} aria-selected={key === value} disabled={unavailable} onClick={() => { if (key !== value) onChange(key); close(true); }}><span>{text}</span><Icon name="check" /></button>)}
    </div>
  </details>;
}

export function ContextWorkspace({ page, data, peerId, kind, refresh, manageContactsRequest = 0, onManageContactsHandled }: {
  page: Page; data: LiveBootstrap | null; peerId: string | null; kind: string | null; refresh: () => void; manageContactsRequest?: number; onManageContactsHandled?: () => void;
}) {
  const { accountId } = useAccountApi();
  const readOnly = data?.readOnly ?? true;
  const directory = useDirectory(data?.sessions || [], readOnly);
  const [selectedKey, setSelectedKey] = useState('');
  const [collapsed, setCollapsed] = useState(false);
  const [persona, setPersona] = useState(data?.persona.id || '');
  useEffect(() => { setPersona(data?.persona.id || ''); }, [data?.persona.id]);
  useEffect(() => { if (peerId && (kind === 'group' || kind === 'private')) setSelectedKey(contactKey({ peerId, kind })); }, [peerId, kind]);
  const selected = directory.contacts.find(contact => contactKey(contact) === selectedKey) || (!selectedKey ? directory.contacts[0] : null) || null;
  const roles = [...new Set([data?.persona.id, ...(data?.sessions.map(session => session.personaId) || [])].filter((id): id is string => !!id))];
  const worldbookPersona = data?.persona.id || '';
  const visiblePersona = page === 'worldbook' ? worldbookPersona : persona;
  const visibleRoles = page === 'worldbook' ? (worldbookPersona ? [worldbookPersona] : []) : roles;
  const session = sessionForContact(data?.sessions || [], selected, persona);
  const personaName = visiblePersona === data?.persona.id ? data.persona.name : visiblePersona;
  const scopeControl = <div className="context-scope-controls">
    <ReadingSelect label={page === 'worldbook' ? '当前角色' : '选择角色历史'} value={visiblePersona} choices={visibleRoles.map(id => [id, id === data?.persona.id ? data.persona.name : id])} onChange={setPersona} disabled={page === 'worldbook'} className="context-persona-select" />
    {page !== 'worldbook' && <button type="button" className="account-icon" aria-label="刷新会话" title="刷新会话" onClick={refresh}><Icon name="refresh" /></button>}
  </div>;
  const illustration = page === 'memory' ? 'plana-puzzled.webp' : page === 'worldbook' ? 'plana-gift.webp' : 'plana-thinking.webp';

  return <>
    <div className="cx-context-layout context-fidelity" data-directory-collapsed={collapsed}>
      <div className="cx-directory-toggle-anchor"><button type="button" className="cx-directory-collapse-button" aria-controls="cx-directory" aria-expanded={!collapsed} aria-label={collapsed ? '展开通讯录' : '收起通讯录'} title={collapsed ? '展开通讯录' : '收起通讯录'} onClick={() => setCollapsed(!collapsed)}><Icon name="previous" /></button></div>
      <ContactDirectory directory={directory} selected={selected} select={contact => setSelectedKey(contactKey(contact))} collapsed={collapsed} manageContactsRequest={manageContactsRequest} onManageContactsHandled={onManageContactsHandled} />
      <div className="cx-route-content" id="cx-route-content">
        <Notice error={directory.writeError || directory.error} retry={() => void directory.refresh()} />
        
        {selected ? page === 'worldbook'
          ? <Worldbook key={JSON.stringify([accountId, contactKey(selected), worldbookPersona])} contact={selected} personaId={worldbookPersona} readOnly={readOnly} scopeControl={scopeControl} />
          : <Conversation key={JSON.stringify([accountId, contactKey(selected), persona, session?.id])} page={page} contact={selected} session={session} personaName={personaName} readOnly={readOnly} scopeControl={scopeControl} refreshBootstrap={refresh} />
          : <Empty>{directory.loading ? '读取通讯录…' : '还没有联系人或群聊'}</Empty>}
      </div>
    </div>
    <figure className="cx-reading-figure" aria-hidden="true"><img className="cx-reading-art" src={assetUrl('visual/ui-art/' + illustration)} alt="" draggable="false" width="192" height="192" /></figure>
  </>;
}

function Conversation({ page, contact, session, personaName, readOnly, scopeControl, refreshBootstrap }: {
  page: Page; contact: Contact; session?: LiveSession; personaName: string; readOnly: boolean; scopeControl: ReactNode; refreshBootstrap: () => void;
}) {
  const { readLive, writeControl } = useAccountApi();
  const alive = useAlive();
  const actionController = useRef<AbortController | null>(null);
  useEffect(() => () => { actionController.current?.abort(); }, []);
  // Missing sessions stay missing: viewing a disabled/historical peer must not register or enable it.
  const load = useCallback((signal: AbortSignal) => session
    ? readLive<LiveDetail>('session?' + new URLSearchParams({ id: session.id, epoch: String(session.epoch) }), signal)
    : Promise.resolve(null), [readLive, session?.id, session?.epoch]);
  const resource = useResource(load);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const setNotice = useFeedback();
  const detail = resource.data;
  const nextSignal = () => {
    actionController.current?.abort();
    const controller = new AbortController();
    actionController.current = controller;
    return controller.signal;
  };
  const mutate = async (payload: object) => {
    if (readOnly || !detail?.session.version || busy) throw Error('当前会话不可编辑，请刷新后重试');
    setBusy(true);
    setFailure('');
    try {
      const result = await writeControl(memoryAction(detail, payload));
      if (result.saved === false) throw Error(resultNotice(result));
      if (alive.current) {
        const feedback = resultFeedback(result);
        setNotice(feedback.text, feedback.tone);
        clearLiveCache();
        refreshBootstrap();
        const signal = nextSignal();
        const fresh = await readLive<LiveBootstrap>('bootstrap', signal);
        const next = fresh.sessions.find(item => item.id === detail.session.id);
        if (next) {
          const updated = await readLive<LiveDetail>('session?' + new URLSearchParams({ id: next.id, epoch: String(next.epoch) }), signal);
          if (alive.current && !signal.aborted) resource.setData(updated);
        } else if (alive.current && !signal.aborted) resource.setData(null);
      }
      return result;
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      if (alive.current) setFailure((error as Error).message);
      throw error;
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const older = async () => {
    if (detail?.nextBefore == null || busy) return;
    setBusy(true);
    try {
      const signal = nextSignal();
      const next = await readLive<LiveDetail>('session?' + new URLSearchParams({ id: detail.session.id, epoch: String(detail.session.epoch), before: String(detail.nextBefore) }), signal);
      if (alive.current && !signal.aborted) resource.setData(current => current ? mergeOlder(current, next) : current);
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return;
      if (alive.current) setFailure((error as Error).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const props = { detail, mutate, busy, readOnly, loading: resource.loading, contactName: contact.name, personaName };
  return <>
    <Notice error={failure || resource.error} retry={() => { clearLiveCache(); void resource.refresh(); }} />
    {page === 'memory'
      ? <MemoryWorkspace {...props} kind={contact.kind} scopeControl={scopeControl} />
      : <div className="cx-workspace cx-layout-split" aria-busy={resource.loading}>
        <ContextHistory {...props} older={older} scopeControl={scopeControl} />
        <aside className="cx-side-panels">
          <CoreMemory {...props} />
          <ContextOperations {...props} />
        </aside>
      </div>}
  </>;
}
export type Mutation = (payload: object) => Promise<unknown>;

