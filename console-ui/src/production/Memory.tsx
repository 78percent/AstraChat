import { useEffect, useRef, useState, type ReactNode } from 'react';
import type { LiveDetail } from '../api/live-data';
import { groupHistory, historyPage, type HistoryRow } from './conversation';
import { Button, Dialog, Empty, Field, Icon, Notice, Switch } from './ui';
import { ReadingSelect, type Mutation } from './ContextWorkspace';
import './context-fidelity.css';

type Props = {
  detail: LiveDetail | null; mutate: Mutation; busy: boolean; readOnly?: boolean;
  loading?: boolean; contactName?: string; personaName?: string;
};
type MessageTarget = { rows: HistoryRow[]; version: string | undefined };
const timeLabel = (time: number) => new Date(time * 1000).toLocaleString('zh-CN', { hour12: false });

function MessageIdentity({ rows, personaName }: { rows: HistoryRow[]; personaName?: string }) {
  const first = rows[0];
  const assistant = first.role === 'assistant';
  const name = assistant ? personaName : first.displayName;
  return <>
    <span className="cx-message-person"><span className={'cx-role-badge ' + (assistant ? 'cx-role-ai' : 'cx-role-user')}>{assistant ? 'AI' : '用户'}</span>{name && <span className="cx-author-name" title={name}>{name}</span>}</span>
    <span className="cx-message-stamp"><time dateTime={new Date(first.time * 1000).toISOString()}>{timeLabel(first.time)}</time>{rows.some(row => row.edited) && <span className="cx-edited">已编辑</span>}</span>
  </>;
}

function MessageContent({ text, expand }: { text: string; expand: () => void }) {
  const ref = useRef<HTMLParagraphElement>(null);
  const [clamped, setClamped] = useState(false);
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const update = () => setClamped(element.scrollHeight > element.clientHeight + 1);
    update();
    const observer = new ResizeObserver(update);
    observer.observe(element);
    return () => observer.disconnect();
  }, [text]);
  return <div className="cx-message-main"><p ref={ref} className="cx-message-content">{text}</p>{clamped && <button type="button" className="cx-expand-message" onClick={expand}>展开全文</button>}</div>;
}

export function ContextHistory({ detail, mutate, busy, older, readOnly = false, loading, personaName, scopeControl }: Props & { older: () => Promise<void>; scopeControl?: ReactNode }) {
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<MessageTarget | null>(null);
  const [removing, setRemoving] = useState<MessageTarget | null>(null);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const groups = groupHistory(detail);
  const visible = historyPage(groups, page);
  const editable = !!detail?.session.version && !readOnly;
  const openEditor = (rows: HistoryRow[]) => {
    setError(''); setText(rows.map(row => row.content).join('\n\n'));
    setEditing({ rows, version: detail?.session.version });
  };
  const change = async (target: MessageTarget, action: string) => {
    if (!editable || busy) return;
    if (action === 'edit_group' && !text.trim()) { setError('请输入消息内容'); return; }
    try {
      await mutate({ action, version: target.version, role: target.rows[0].role, messages: target.rows.map(({ sequence, index }) => ({ sequence, index })), ...(action === 'edit_group' ? { text } : {}) });
      setEditing(null); setRemoving(null); setError('');
    } catch (failure) { setError((failure as Error).message); }
  };
  const pages = Array.from({ length: visible.pages }, (_, index) => index + 1).filter(number => number === 1 || number === visible.pages || Math.abs(number - visible.current) <= 1);
  return <section className="cx-history-block" aria-label="会话历史">
    <div className="cx-section-heading context-history-heading"><h2><Icon name="contextHistory" />对话历史</h2>{scopeControl}</div>
    <div className="cx-message-list">
      {visible.rows.map(rows => <article className={'cx-message-card ' + (rows[0].role === 'assistant' ? 'cx-ai' : 'cx-user')} key={rows[0].id}>
        <div className="cx-message-author"><MessageIdentity rows={rows} personaName={personaName} /></div>
        <MessageContent text={rows.map(row => row.content).join('\n\n')} expand={() => openEditor(rows)} />
        <div className="cx-message-actions">
          <button type="button" aria-label={'编辑 ' + timeLabel(rows[0].time) + ' 的消息'} disabled={busy || !editable} onClick={() => openEditor(rows)}><Icon name="edit" /><span>编辑</span></button>
          <button type="button" aria-label={'删除 ' + timeLabel(rows[0].time) + ' 的消息'} disabled={busy || !editable} onClick={() => { setError(''); setRemoving({ rows, version: detail?.session.version }); }}><Icon name="delete" /><span>删除</span></button>
        </div>
      </article>)}
      {!groups.length && <Empty>{loading ? '读取会话…' : '当前会话暂无消息'}</Empty>}
    </div>
    <div className="cx-history-bottom">
      <nav className="cx-pagination" aria-label="会话历史分页">
        <Button className="cx-page-arrow" icon="previous" aria-label="上一页" title="上一页" disabled={visible.current === 1 || busy} onClick={() => setPage(visible.current - 1)} />
        <div className="cx-page-dots">{pages.map((number, index) => <span className="context-page-position" key={number}>
          {index > 0 && number - pages[index - 1] > 1 && <span className="cx-page-gap" aria-hidden="true">…</span>}
          <Button className="cx-page-dot" aria-label={'第 ' + number + ' 页，共 ' + visible.pages + ' 页'} title={'第 ' + number + ' 页'} aria-current={number === visible.current ? 'page' : undefined} disabled={busy} onClick={() => setPage(number)}><span className="cx-pagination-dot" aria-hidden="true" /></Button>
        </span>)}</div>
        <Button className="cx-page-arrow" icon="next" aria-label="下一页" title="下一页" disabled={visible.current === visible.pages || busy} onClick={() => setPage(visible.current + 1)} />
      </nav>
      {detail?.nextBefore != null && <Button className="context-load-older" disabled={busy} onClick={() => void older()}>加载更早记录</Button>}
    </div>
    {editing && <Dialog className="context-fidelity-dialog cx-message-dialog context-message-dialog" title={editable ? '编辑消息' : '消息全文'} busy={busy} onClose={() => setEditing(null)} onSubmit={editable ? () => change(editing, 'edit_group') : undefined}>
      <div className="cx-dialog-message-meta"><MessageIdentity rows={editing.rows} personaName={personaName} /></div>
      <textarea className="cx-message-editor" aria-label="完整消息内容" required readOnly={!editable} maxLength={10000} value={text} onChange={event => setText(event.target.value)} />
      <Notice error={error} />
    </Dialog>}
    {removing && <Dialog className="context-fidelity-dialog" title="删除这条消息？" busy={busy} submit="删除" onClose={() => setRemoving(null)} onSubmit={() => change(removing, 'delete_group')}><p className="dialog-note">仅删除这条消息，其他消息保留。</p><Notice error={error} /></Dialog>}
  </section>;
}

// Conversation's account/contact/persona/session key owns identity resets.
// Keep a dirty draft's original version even when unrelated settings/history refresh.
function useSummaryDraft(detail: LiveDetail | null) {
  const [draft, setDraft] = useState<{ text: string; initialText: string; version: string | undefined } | null>(null);
  return {
    text: draft?.text ?? detail?.summary ?? '',
    version: draft ? draft.version : detail?.session.version,
    dirty: draft !== null,
    change: (text: string) => setDraft(current => {
      const initialText = current?.initialText ?? detail?.summary ?? '';
      return text === initialText ? null : { text, initialText, version: current ? current.version : detail?.session.version };
    }),
    saved: () => setDraft(current => current === draft ? null : current),
  };
}

export function CoreMemory({ detail, mutate, busy, readOnly = false }: Props) {
  const summary = useSummaryDraft(detail);
  const [intervalText, setIntervalText] = useState(String(detail?.memberMemory?.settings.interval ?? 20));
  const [error, setError] = useState('');
  const settings = detail?.memberMemory?.settings;
  const savedInterval = settings?.interval;
  useEffect(() => { if (savedInterval !== undefined) setIntervalText(String(savedInterval)); }, [savedInterval]);
  const parsedInterval = /^\d+$/.test(intervalText.trim()) ? Number(intervalText.trim()) : Number.NaN;
  const intervalValid = Number.isInteger(parsedInterval) && parsedInterval >= 1 && parsedInterval <= 100000;
  const intervalDirty = !!settings && (!intervalValid || parsedInterval !== settings.interval);
  const disabled = busy || readOnly || !detail?.session.version;
  const write = async (payload: object, onSaved?: () => void) => {
    if (disabled) return;
    setError('');
    try { await mutate(payload); onSaved?.(); } catch (failure) { setError((failure as Error).message); }
  };
  return <section className="cx-core-block" aria-label="核心记忆">
    <div className="cx-section-heading"><h2><Icon name="memory" />核心记忆</h2></div>
    <textarea className="cx-core-editor" aria-label="当前会话核心记忆" placeholder="记录这个会话需要一直记得的事…" value={summary.text} disabled={disabled} onChange={event => summary.change(event.target.value)} />
    <Notice error={error} />
    <div className="cx-summary-controls" role="group" aria-label="自动学习记忆条目">
      <div className="cx-summary-enable"><span>自动学习记忆条目</span><Switch className="cx-summary-switch" label="自动学习记忆条目" checked={!!settings?.enabled} disabled={!settings || disabled} onChange={enabled => void write({ action: 'member_settings', enabled, interval: settings?.interval, expectedRevision: settings?.revision })} /></div>
      <label className="cx-summary-interval"><span>学习间隔</span><input type="number" aria-label="学习间隔（轮）" min={1} max={100000} step={1} disabled={!settings?.enabled || disabled} value={intervalText} onChange={event => setIntervalText(event.target.value)} /><span>轮</span></label>
      {intervalDirty && <Button icon="save" className="context-save-interval" aria-label="保存学习设置" title={intervalValid ? '保存学习设置' : '请输入 1 到 100000 之间的正整数'} disabled={disabled || !intervalValid} onClick={() => void write({ action: 'member_settings', enabled: settings.enabled, interval: parsedInterval, expectedRevision: settings.revision })} />}
    </div>
    <div className="cx-core-footer">
      <Button className="cx-summarize-button" disabled title="当前接口未提供核心记忆总结；自动学习仅更新记忆条目">立即总结</Button>
      <Button icon="save" className="primary" disabled={disabled || !summary.dirty} onClick={() => void write({ action: 'summary', text: summary.text, version: summary.version }, summary.saved)}>保存</Button>
    </div>
    {settings?.last_error && <Notice error="上次记忆条目学习未完成，现有记忆已保留。" />}
  </section>;
}

export function ContextOperations({ detail, mutate, busy, readOnly = false, contactName = '', personaName = '' }: Props) {
  const [backup, setBackup] = useState(true);
  const [confirmation, setConfirmation] = useState<{ action: 'clear' | 'restore'; version: string; backupId?: string; createdAt?: number } | null>(null);
  const [error, setError] = useState('');
  const disabled = busy || readOnly || !detail?.session.version;
  const open = (action: 'clear' | 'restore') => {
    if (disabled || !detail?.session.version) return;
    setError('');
    setConfirmation({ action, version: detail.session.version, backupId: detail.backups?.[0]?.id, createdAt: detail.backups?.[0]?.createdAt });
  };
  const submit = async () => {
    if (!confirmation || disabled) return;
    try {
      await mutate(confirmation.action === 'clear' ? { action: 'clear', version: confirmation.version, backup } : { action: 'restore', version: confirmation.version, backupId: confirmation.backupId });
      setConfirmation(null);
    } catch (failure) { setError((failure as Error).message); }
  };
  return <section className="cx-manage-block" aria-label="会话操作">
    <div className="cx-section-heading"><h2><Icon name="archive" />会话操作</h2></div>
    <div className="cx-backup-choice"><span>清空前自动备份</span><Switch className="cx-backup-switch" label="清空前自动备份" checked={backup} disabled={disabled} onChange={setBackup} /></div>
    <div className="cx-manage-actions">
      <div className="cx-operation-row"><Button className="cx-clear-button" icon="delete" disabled={disabled} onClick={() => open('clear')}>一键清空</Button></div>
      <div className="cx-operation-row"><Button className="cx-restore-button" icon="restore" disabled={disabled || !detail?.backups?.length} onClick={() => open('restore')}>恢复备份</Button></div>
    </div>
    {confirmation && <Dialog className="context-fidelity-dialog" title={confirmation.action === 'clear' ? `清空“${contactName}”的上下文？` : '恢复上下文备份'} busy={busy} submit={confirmation.action === 'clear' ? '清空' : '恢复'} onClose={() => setConfirmation(null)} onSubmit={submit}>
      {confirmation.action === 'restore' && confirmation.createdAt != null && <p className="cx-backup-summary"><time>{timeLabel(confirmation.createdAt)}</time></p>}
      <p className="dialog-note">{confirmation.action === 'clear' ? `清空“${personaName}”下的会话历史、核心记忆和成员记忆。${backup ? '清空前保存一份备份，覆盖上一份。' : '本次不创建备份。'}` : '用这份备份替换当前会话历史与记忆。'}</p>
      <Notice error={error} />
    </Dialog>}
  </section>;
}

export function MemoryWorkspace({ detail, mutate, busy, readOnly = false, kind, scopeControl }: Props & { kind: 'private' | 'group'; scopeControl?: ReactNode }) {
  const [tab, setTab] = useState<'core' | 'entries'>('core');
  const [owner, setOwner] = useState('');
  const summary = useSummaryDraft(detail);
  const [editing, setEditing] = useState<NonNullable<LiveDetail['memberMemory']>['entries'][number] | null>(null);
  const [removing, setRemoving] = useState<typeof editing>(null);
  const [editVersion, setEditVersion] = useState<string | undefined>();
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  const [summaryError, setSummaryError] = useState('');
  const memory = detail?.memberMemory;
  const owners = [...new Map(memory?.entries.filter(entry => entry.ownerId).map(entry => [entry.ownerId, entry.ownerLabel || entry.ownerId])).entries()];
  const entries = memory?.entries.filter(entry => kind === 'private' || entry.ownerId === owner) || [];
  const disabled = busy || readOnly || !detail?.session.version;
  const saveSummary = async () => {
    if (disabled || owner) return;
    setSummaryError('');
    try { await mutate({ action: 'summary', text: summary.text, version: summary.version }); summary.saved(); } catch (failure) { setSummaryError((failure as Error).message); }
  };
  const edit = async () => {
    if (!editing || disabled) return;
    if (!text.trim()) { setError('请输入记忆内容'); return; }
    try { await mutate({ action: 'member_edit', version: editVersion, entryId: editing.id, entryRevision: editing.revision, text }); setEditing(null); }
    catch (failure) { setError((failure as Error).message); }
  };
  const forget = async () => {
    if (!removing || disabled) return;
    try { await mutate({ action: 'member_forget', version: editVersion, entryId: removing.id, entryRevision: removing.revision }); setRemoving(null); }
    catch (failure) { setError((failure as Error).message); }
  };
  return <section className="refined-memory reading-memory context-memory" aria-label="长期记忆">
    <div className="reading-memory-main">
      <div className="refined-memory-toolbar">
        <div className="refined-segments" role="group" aria-label="记忆类型">
          <button type="button" aria-pressed={tab === 'core'} className={tab === 'core' ? 'selected' : ''} disabled={!!owner} title={owner ? '成员记忆以条目保存，未提供独立核心记忆' : undefined} onClick={() => setTab('core')}>核心记忆</button>
          <button type="button" aria-pressed={tab === 'entries'} className={tab === 'entries' ? 'selected' : ''} onClick={() => setTab('entries')}>记忆条目</button>
        </div>
        {kind === 'group' && <ReadingSelect label="记忆归属" value={owner} choices={[[ '', '群共同记忆' ], ...owners]} onChange={value => { setOwner(value); if (value) setTab('entries'); }} />}
        {scopeControl}
      </div>
      {tab === 'core' ? <>
        <textarea className="refined-memory-editor" aria-label="核心记忆内容" placeholder="记下希望一直记得的事…" value={summary.text} disabled={disabled || !!owner} onChange={event => summary.change(event.target.value)} />
        <Notice error={summaryError} />
        <div className="refined-editor-footer"><Button className="primary" disabled={disabled || !!owner || !summary.dirty} onClick={() => void saveSummary()}>保存记忆</Button></div>
      </> : <div className="refined-memory-entries">
        {entries.map(entry => <article className="refined-memory-entry" key={entry.id}><p>{entry.content}</p><div className="reading-entry-actions">
          <Button icon="memoryEdit" disabled={disabled} onClick={() => { setText(entry.content); setError(''); setEditVersion(detail?.session.version); setEditing(entry); }}>编辑</Button>
          <Button icon="delete" className="danger" disabled={disabled} onClick={() => { setError(''); setEditVersion(detail?.session.version); setRemoving(entry); }}>忘记</Button>
        </div></article>)}
        {!entries.length && <div className="refined-empty">还没有记忆条目</div>}
      </div>}
    </div>
    <aside className="reading-memory-tools" aria-label="记忆操作">
      <h2>记忆操作</h2>
      <div className="reading-menu">
        <Button icon="plus" className="primary" disabled title="当前接口未提供新增记忆；已有记忆仍可编辑">新增记忆</Button>
        <div className="reading-menu-separator" />
        <Button icon="history" disabled title="当前接口仅能恢复整个上下文，尚不支持仅恢复记忆">恢复备份</Button>
        <Button icon="delete" className="danger reading-clear-button" disabled title="当前接口未提供仅清空记忆；可在条目中逐条忘记">清空</Button>
      </div>
    </aside>
    {editing && <Dialog className="context-fidelity-dialog context-memory-dialog" title="编辑记忆" busy={busy} onClose={() => setEditing(null)} onSubmit={edit}>
      <Field label="记忆内容"><textarea rows={8} required maxLength={10000} value={text} onChange={event => setText(event.target.value)} /></Field><Notice error={error} />
    </Dialog>}
    {removing && <Dialog className="context-fidelity-dialog context-memory-dialog" title="忘记这条记忆？" busy={busy} submit="忘记" onClose={() => setRemoving(null)} onSubmit={forget}><p className="dialog-note">对话记录仍然保留。</p><Notice error={error} /></Dialog>}
  </section>;
}
