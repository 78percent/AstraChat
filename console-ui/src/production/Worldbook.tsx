import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useAccountApi } from '../api/account-scope';
import type { Entry, Features } from '../api/feature-types';
import { useAlive, useResource } from './hooks';
import { worldbookRequest, resultNotice, type Contact } from './model';
import { useFeedback, Button, Dialog, Field, Icon, Notice, Switch } from './ui';
import { ReadingSelect } from './ContextWorkspace';
import './context-fidelity.css';

export function Worldbook({ contact, personaId, readOnly = false, scopeControl }: {
  contact: Contact; personaId: string; readOnly?: boolean; scopeControl?: ReactNode;
}) {
  const { writeControl } = useAccountApi();
  const alive = useAlive();
  const checkScope = useCallback((result: Features & { scope?: { channel: string; kind: string; peerId: string } }) => {
    if (result.personaId !== personaId) throw Error('当前角色已变化，请刷新会话后重试');
    if (result.scope?.channel !== 'native' || result.scope.kind !== contact.kind || result.scope.peerId !== contact.peerId) throw Error('未返回此联系人的世界书，请刷新后重试');
    return result;
  }, [contact.kind, contact.peerId, personaId]);
  const load = useCallback(async () => {
    if (!personaId) throw Error('尚未读取当前角色，请刷新会话');
    return checkScope(await writeControl<Features>(worldbookRequest(contact, personaId)));
  }, [writeControl, contact.kind, contact.peerId, personaId, checkScope]);
  const resource = useResource(load);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [open, setOpen] = useState<string[]>([]);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const setNotice = useFeedback();
  const [removing, setRemoving] = useState<string | null>(null);
  const [options, setOptions] = useState<Entry | null>(null);
  const locked = busy || readOnly || !resource.data;
  useEffect(() => { if (resource.data) setEntries(structuredClone(resource.data.entries)); }, [resource.data]);
  const update = (id: string, patch: Partial<Entry>) => setEntries(items => items.map(entry => entry.id === id ? { ...entry, ...patch } : entry));
  const move = (index: number, step: number) => setEntries(items => {
    if (index + step < 0 || index + step >= items.length) return items;
    const next = [...items];
    [next[index], next[index + step]] = [next[index + step], next[index]];
    return next;
  });
  const save = async () => {
    if (locked || !resource.data) return;
    if (entries.some(entry => !entry.content.trim())) { setError('请填写条目内容'); return; }
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await writeControl<Features & { saved?: boolean }>(worldbookRequest(contact, personaId, resource.data.revision, entries.map(entry => ({ ...entry, keywords: entry.keywords.map(keyword => keyword.trim()).filter(Boolean) }))));
      if (result.saved === false) throw Error(resultNotice(result));
      if (alive.current) { resource.setData(checkScope(result)); setNotice(resultNotice(result)); }
    } catch (failure) { if (alive.current) setError((failure as Error).message); }
    finally { if (alive.current) setBusy(false); }
  };
  const matches = (entry: Entry) => (entry.title + ' ' + entry.content + ' ' + entry.keywords.join(' ')).toLowerCase().includes(query.toLowerCase());
  const reset = () => {
    if (!resource.data || locked) return;
    setEntries(structuredClone(resource.data.entries)); setOpen([]); setQuery(''); setError(''); setNotice('');
  };
  return <section className="refined-library lib-worldbook context-worldbook" aria-label="世界书">
    <Notice error={error || resource.error} retry={resource.error ? () => void resource.refresh() : undefined} />
    <div className="lib-world-toolbar">
      <h2><Icon name="worldbook" /><span>条目</span></h2>
      <div className="reading-book-tools">
        <input className="lib-book-search" type="search" aria-label="搜索世界书条目" placeholder="搜索条目" value={query} onChange={event => setQuery(event.target.value)} />
        <Button icon="plus" disabled={locked || entries.length >= 20} title={entries.length >= 20 ? '最多保存 20 个条目' : undefined} onClick={() => {
          const id = crypto.randomUUID();
          setEntries(items => [...items, { id, title: '', content: '', enabled: true, mode: 'always', position: 'before', keywords: [] }]);
          setOpen(items => [...items, id]); setQuery('');
        }}>新增条目</Button>
        <Button className="primary" disabled={locked || JSON.stringify(entries) === JSON.stringify(resource.data?.entries)} onClick={() => void save()}>保存世界书</Button>
        {scopeControl}
        <button type="button" className="account-icon" aria-label="刷新世界书" title="刷新世界书" disabled={busy || resource.loading} onClick={() => void resource.refresh()}><Icon name="refresh" /></button>
      </div>
    </div>
    <div className="lib-world-list">
      {entries.map((entry, index) => {
        const expanded = open.includes(entry.id);
        return <article className={'lib-world-entry ' + (!entry.enabled ? 'is-disabled' : '')} key={entry.id} hidden={!matches(entry)}>
          <div className="lib-book-heading">
            <button type="button" className="lib-book-expand" aria-expanded={expanded} aria-controls={'context-book-' + entry.id} onClick={() => setOpen(items => expanded ? items.filter(id => id !== entry.id) : [...items, entry.id])}>
              <span className="lib-order">{String(index + 1).padStart(2, '0')}</span><span className="lib-book-title">{entry.title || '未命名条目'}</span><span className={'lib-book-chevron ' + (expanded ? 'expanded' : '')}><Icon name="chevron" /></span>
            </button>
            <div className="lib-inline-actions">
              <Switch label={'启用 ' + (entry.title || '条目 ' + (index + 1))} checked={entry.enabled} disabled={locked} onChange={enabled => update(entry.id, { enabled })} />
              <WorldbookMenu>
                <Button disabled={locked} onClick={() => setOpen(items => items.includes(entry.id) ? items : [...items, entry.id])}>编辑</Button>
                <Button disabled={locked || index === 0} onClick={() => move(index, -1)}>上移</Button>
                <Button disabled={locked || index === entries.length - 1} onClick={() => move(index, 1)}>下移</Button>
                <Button className="danger" disabled={locked} onClick={() => setRemoving(entry.id)}>删除</Button>
                <div className="context-menu-separator" />
                <Button disabled={locked} onClick={() => setOptions(structuredClone(entry))}>触发与位置</Button>
              </WorldbookMenu>
            </div>
          </div>
          {expanded && <div className="lib-book-editor" id={'context-book-' + entry.id}>
            <Field label="标题"><input value={entry.title} disabled={locked} onChange={event => update(entry.id, { title: event.target.value })} /></Field>
            <Field label="内容"><textarea rows={7} value={entry.content} disabled={locked} onChange={event => update(entry.id, { content: event.target.value })} /></Field>
            {entry.mode === 'keyword' && <div className="lib-keywords"><Field label="关键词"><input value={entry.keywords.join(', ')} disabled={locked} onChange={event => update(entry.id, { keywords: event.target.value.split(/[,，]/) })} /></Field></div>}
          </div>}
        </article>;
      })}
      {!entries.length && <div className="lib-empty"><Icon name="worldbook" /><span>{resource.loading ? '读取世界书…' : '暂无世界书条目'}</span></div>}
      {!!entries.length && !entries.some(matches) && <div className="lib-empty"><Icon name="worldbook" /><span>没有匹配的条目</span></div>}
    </div>
    {(!!entries.length || !!resource.data?.entries.length) && <div className="lib-world-footer"><Button className="reading-reset" disabled={locked} onClick={reset}>重置修改</Button></div>}
    {removing && <Dialog className="context-fidelity-dialog context-worldbook-dialog" title="删除世界书条目？" busy={busy} submit="删除" onClose={() => setRemoving(null)} onSubmit={() => {
      if (locked) return;
      setEntries(items => items.filter(entry => entry.id !== removing)); setOpen(items => items.filter(id => id !== removing)); setRemoving(null);
    }}><p className="dialog-note">保存世界书后生效。</p></Dialog>}
    {options && <Dialog className="context-fidelity-dialog context-worldbook-options" title="触发与位置" busy={busy} onClose={() => setOptions(null)} onSubmit={() => {
      if (locked) return;
      update(options.id, { mode: options.mode, position: options.position, keywords: options.keywords });
      setOpen(items => items.includes(options.id) ? items : [...items, options.id]); setOptions(null);
    }}>
      <div className="field"><span className="reading-field-label">触发方式</span><ReadingSelect label="触发方式" choices={[[ 'always', '始终生效' ], [ 'keyword', '关键词触发' ]]} value={options.mode} onChange={mode => setOptions({ ...options, mode: mode as Entry['mode'] })} /></div>
      <div className="field"><span className="reading-field-label">插入位置</span><ReadingSelect label="插入位置" choices={[[ 'before', '人设之前' ], [ 'after', '人设之后' ]]} value={options.position} onChange={position => setOptions({ ...options, position: position as Entry['position'] })} /></div>
      {options.mode === 'keyword' && <Field label="关键词"><input required value={options.keywords.join(', ')} onChange={event => setOptions({ ...options, keywords: event.target.value.split(/[,，]/) })} /></Field>}
    </Dialog>}
  </section>;
}

function WorldbookMenu({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => { if (event.target instanceof Node && !ref.current?.contains(event.target)) setOpen(false); };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);
  return <details ref={ref} className="quiet-menu" open={open} onToggle={event => setOpen(event.currentTarget.open)} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false); }} onKeyDown={event => {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); setOpen(false); ref.current?.querySelector('summary')?.focus(); }
  }}>
    <summary aria-label="条目操作" aria-expanded={open}><Icon name="more" /></summary>
    <div className="quiet-menu-items" onClick={event => { if ((event.target as HTMLElement).closest('button')) setOpen(false); }}>{children}</div>
  </details>;
}

