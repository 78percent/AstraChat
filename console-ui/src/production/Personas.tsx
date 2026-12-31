import { useCallback, useEffect, useRef, useState } from 'react';
import { useAccountApi } from '../api/account-scope';
import { assetUrl } from '../api/http';
import type { LiveBootstrap } from '../api/live-data';
import { useAlive, useResource } from './hooks';
import { useFeedback, Button, Dialog, Empty, Field, Icon, Notice } from './ui';
import { resultFeedback } from './model';
import './library-fidelity.css';

type Persona = { id: string; name: string; filename: string; revision: string; active: boolean };
type Draft = { name: string; prompt: string };
type Editor = { persona: Persona | 'new'; draft: Draft; original: Draft; configVersion: string };
const covers = ['bloom', 'portico', 'moonridge'];
const changed = (editor: Editor) => editor.draft.name !== editor.original.name || editor.draft.prompt !== editor.original.prompt;

export function Personas({ data, refresh }: { data: LiveBootstrap; refresh: () => Promise<void> }) {
  const { writeControl } = useAccountApi();
  const alive = useAlive();
  const load = useCallback(() => writeControl<{ personas: Persona[] }>({ op: 'personas' }), [writeControl]);
  const resource = useResource(load);
  useEffect(() => {
    const onReplicaSync = () => { void resource.refresh(); };
    window.addEventListener('console-replica-ready', onReplicaSync);
    window.addEventListener('console-replica-replaced', onReplicaSync);
    return () => {
      window.removeEventListener('console-replica-ready', onReplicaSync);
      window.removeEventListener('console-replica-replaced', onReplicaSync);
    };
  }, [resource.refresh]);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Editor>>({});
  const [newDraft, setNewDraft] = useState<Editor | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const setNotice = useFeedback();
  const [preview, setPreview] = useState(false);
  const [confirmUse, setConfirmUse] = useState(false);
  const [remove, setRemove] = useState(false);
  const [replacement, setReplacement] = useState('');
  const coverStyles = useRef(new Map<string, string>());
  const returnFocus = useRef<string | null>(null);
  const backButton = useRef<HTMLButtonElement>(null);
  const cards = resource.data?.personas || [];
  const selected = editor?.persona && editor.persona !== 'new' ? editor.persona : null;
  const active = selected ? (cards.find(card => card.id === selected.id)?.active ?? selected.active) : false;
  const editorKey = editor ? selected?.id || 'new' : null;

  // Covers decorate real catalog entries; their assignment survives active-first reordering.
  const coverStyle = (id: string) => {
    if (!coverStyles.current.has(id)) coverStyles.current.set(id, covers[coverStyles.current.size % covers.length]);
    return coverStyles.current.get(id)!;
  };

  useEffect(() => {
    if (editorKey) backButton.current?.focus({ preventScroll: true });
  }, [editorKey]);
  useEffect(() => {
    if (busy || !returnFocus.current) return;
    const target = document.getElementById(returnFocus.current);
    if (target) { target.focus({ preventScroll: true }); returnFocus.current = null; }
  }, [editor, resource.data, busy]);

  const forgetDraft = (id: string) => setDrafts(previous => {
    const next = { ...previous };
    delete next[id];
    return next;
  });
  const leave = (discardNew = false) => {
    if (!editor || busy) return;
    if (editor.persona === 'new') {
      setNewDraft(discardNew ? null : editor);
      returnFocus.current = 'library-new-persona';
    } else {
      const id = editor.persona.id;
      if (changed(editor)) setDrafts(previous => ({ ...previous, [id]: editor }));
      else forgetDraft(id);
      returnFocus.current = `library-persona-${id}`;
    }
    setEditor(null);
    setError('');
  };
  const open = async (card: Persona | 'new') => {
    setError('');
    setNotice('');
    if (card === 'new') {
      const blank = { name: '', prompt: '' };
      setEditor(newDraft || { persona: 'new', draft: blank, original: blank, configVersion: data.configVersion });
      return;
    }
    const retained = drafts[card.id];
    if (retained) {
      // Keep the draft's original version so a concurrent update still conflicts on save.
      setEditor({ ...retained, persona: card });
      return;
    }
    setBusy(true);
    try {
      const result = await writeControl<Persona & { prompt: string }>({ op: 'persona_read', filename: card.filename });
      if (!alive.current) return;
      const draft = { name: result.name, prompt: result.prompt };
      setEditor({ persona: result, draft, original: draft, configVersion: data.configVersion });
    } catch (e) { if (alive.current) setError((e as Error).message); }
    finally { if (alive.current) setBusy(false); }
  };
  const updateDraft = (value: Partial<Draft>) => setEditor(current => current && ({ ...current, draft: { ...current.draft, ...value } }));
  const reload = async () => {
    await refresh();
    if (alive.current) await resource.refresh();
  };
  const save = async () => {
    if (!editor || busy || data.readOnly) return;
    if (!editor.draft.name.trim() || !editor.draft.prompt.trim()) {
      setError(!editor.draft.name.trim() ? '请填写角色名称' : '请填写角色描述');
      document.getElementById(!editor.draft.name.trim() ? 'lib-persona-name' : 'lib-persona-text')?.focus();
      return;
    }
    setBusy(true);
    setError('');
    try {
      const result = await writeControl({
        op: 'persona_save', configVersion: editor.configVersion,
        id: selected?.id, name: editor.draft.name.trim(), prompt: editor.draft.prompt,
      });
      if (!alive.current) return;
      if (selected) forgetDraft(selected.id); else setNewDraft(null);
      returnFocus.current = selected ? `library-persona-${selected.id}` : 'library-new-persona';
      const fb = resultFeedback(result);
      setNotice(fb.text, fb.tone);
      setEditor(null);
      await reload();
    } catch (e) { if (alive.current) setError((e as Error).message); }
    finally { if (alive.current) setBusy(false); }
  };
  const select = async () => {
    if (!editor || !selected || busy || data.readOnly) return;
    setBusy(true);
    setError('');
    try {
      const result = await writeControl<{ configVersion: string }>({
        op: 'persona_select', configVersion: editor.configVersion, filename: selected.filename,
      });
      if (!alive.current) return;
      resource.setData(current => current && ({ personas: current.personas.map(card => ({ ...card, active: card.id === selected.id })) }));
      setEditor(current => current && ({ ...current, configVersion: result.configVersion, persona: { ...selected, active: true } }));
      returnFocus.current = 'library-save-persona';
      setConfirmUse(false);
      const fb = resultFeedback(result);
      setNotice(fb.text, fb.tone);
      await reload();
    } catch (e) { if (alive.current) setError((e as Error).message); }
    finally { if (alive.current) setBusy(false); }
  };
  const removeCard = async () => {
    if (!editor || !selected || busy || data.readOnly) return;
    setBusy(true);
    setError('');
    try {
      let configVersion = editor.configVersion;
      if (active) {
        if (!replacement) throw Error('请选择替代角色');
        const result = await writeControl<{ configVersion: string }>({ op: 'persona_select', configVersion, filename: replacement });
        if (!alive.current) return;
        configVersion = result.configVersion;
        setEditor(current => current && ({ ...current, configVersion, persona: { ...selected, active: false } }));
        resource.setData(current => current && ({ personas: current.personas.map(card => ({ ...card, active: card.filename === replacement })) }));
        await refresh();
        if (!alive.current) return;
      }
      const result = await writeControl({ op: 'persona_delete', configVersion, filename: selected.filename });
      if (!alive.current) return;
      forgetDraft(selected.id);
      returnFocus.current = 'library-new-persona';
      const fb = resultFeedback(result);
      setNotice(fb.text, fb.tone);
      setRemove(false);
      setEditor(null);
      await reload();
    } catch (e) { if (alive.current) setError((e as Error).message); }
    finally { if (alive.current) setBusy(false); }
  };
  const style = selected ? coverStyle(selected.id) : covers[coverStyles.current.size % covers.length];

  return <>
    <div className="persona-folio library-personas">
      {!(remove || confirmUse) && <Notice error={error || resource.error} retry={resource.error ? () => void resource.refresh() : undefined} />}
      
      {!editor ? <section className="folio-collection" aria-labelledby="folio-library-title">
        <header className="folio-toolbar">
          <h2 id="folio-library-title">角色库 <span>{cards.length}</span></h2>
          <div className="folio-tools">
            <Button id="library-new-persona" icon="plus" className="primary" data-action="lib-new-persona" disabled={busy || data.readOnly} onClick={() => void open('new')}>新建角色</Button>
          </div>
        </header>
        {!!cards.length && <ul className="folio-grid">{cards.map(card => {
          const cover = coverStyle(card.id);
          return <li key={card.id}>
            <button id={`library-persona-${card.id}`} type="button" className={`folio-cover folio-${cover}`} disabled={busy} title={`编辑「${card.name}」`} onClick={() => void open(card)}>
              <span className="folio-cover-head"><span className="folio-cover-name">{card.name}</span></span>
              <img className="folio-art" src={assetUrl(`visual/ui-art/persona-${cover}.svg`)} width="240" height="166" alt="" draggable="false" />
              <span className="folio-imprint">
                {card.active && <span><Icon name="check" />使用中</span>}
                {drafts[card.id] && <span>有草稿</span>}
                <Icon name="arrow" />
              </span>
            </button>
          </li>;
        })}</ul>}
        {!cards.length && <Empty>{resource.loading ? '读取角色库…' : resource.error ? '角色库暂不可用' : '暂无角色卡'}</Empty>}
      </section> : <section className="folio-manuscript" aria-label={selected ? '编辑角色' : '新建角色'}>
        <div className="folio-edit-nav">
          <button ref={backButton} type="button" className="folio-back" disabled={busy} onClick={() => leave()}><Icon name="arrow" />返回角色库</button>
        </div>
        <div className="folio-editor-grid">
          <button type="button" className={`folio-editor-cover folio-${style}`} disabled title="封面选择尚未接入保存接口" aria-label="角色封面，暂不支持更换">
            <img src={assetUrl(`visual/ui-art/persona-${style}.svg`)} width="320" height="400" alt="角色封面" />
            <span>更换封面</span>
          </button>
          <div className="folio-editor-fields">
            <label className="folio-title-field" htmlFor="lib-persona-name">
              <span>角色名称</span>
              <input id="lib-persona-name" className="persona-name-input" maxLength={100} required placeholder="例如：普拉娜" value={editor.draft.name} disabled={busy} onChange={event => updateDraft({ name: event.target.value })} />
            </label>
            <div className="folio-writing">
              <div className="folio-writing-head">
                <label htmlFor="lib-persona-text">角色描述</label>
                {selected && <button type="button" className="folio-preview" disabled={busy} onClick={() => setPreview(true)}><Icon name="eye" />预览提示词</button>}
              </div>
              <textarea id="lib-persona-text" maxLength={32000} required spellCheck={false} placeholder={'写下角色是谁、如何说话，以及与你的关系。\n例如：一位温和的旅伴，回答简短自然，偶尔开个轻松的玩笑。'} value={editor.draft.prompt} disabled={busy} onChange={event => updateDraft({ prompt: event.target.value })} />
            </div>
            <footer className="folio-editor-actions">
              {!selected ? <button type="button" className="link-button" disabled={busy} onClick={() => leave(true)}>取消新建</button> : <button type="button" className="link-button" data-action="lib-delete-persona" disabled={busy || data.readOnly || cards.length < 2} title={cards.length < 2 ? '请保留一个可用角色' : undefined} onClick={() => {
                setError(''); setReplacement(cards.find(card => card.id !== selected.id)?.filename || ''); setRemove(true);
              }}>删除角色</button>}
              <div className="folio-tools">
                {selected && !active && <Button disabled={busy || data.readOnly} onClick={() => { setError(''); setConfirmUse(true); }}>使用角色</Button>}
                <Button id="library-save-persona" className="primary" disabled={busy || data.readOnly} onClick={() => void save()}>{active ? '保存修改' : '保存并使用'}</Button>
              </div>
            </footer>
          </div>
        </div>
      </section>}
    </div>
    <figure className="folio-seedling" aria-hidden="true"><img src={assetUrl('visual/ui-art/plana-seedling.webp')} alt="" draggable="false" width="180" height="180" /></figure>
    {preview && editor && <Dialog className="library-dialog library-prompt-dialog" title="提示词预览" onClose={() => setPreview(false)}>
      <div className="refined-library persona-prompt-preview"><pre className="lib-prompt-preview">{editor.draft.prompt}</pre></div>
    </Dialog>}
    {confirmUse && selected && <Dialog className="library-dialog" title={`使用“${selected.name}”？`} busy={busy} submit="使用角色" onClose={() => { setConfirmUse(false); setError(''); }} onSubmit={select}>
      <Notice error={error} /><p className="dialog-note">切换角色会打开该角色的上下文，原有记录会保留。</p>
    </Dialog>}
    {remove && selected && <Dialog className="library-dialog" title={`删除“${selected.name}”？`} busy={busy} submit="删除" onClose={() => { setRemove(false); setError(''); }} onSubmit={removeCard}>
      <Notice error={error} />
      <div className="refined-library library-persona-delete">
        {active && <Field label="切换到"><select required value={replacement} onChange={event => setReplacement(event.target.value)}>{cards.filter(card => card.id !== selected.id).map(card => <option key={card.id} value={card.filename}>{card.name}</option>)}</select></Field>}
        <p className="dialog-note">已有会话记录保留。</p>
      </div>
    </Dialog>}
  </>;
}



