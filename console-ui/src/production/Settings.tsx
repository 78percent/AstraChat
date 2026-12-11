import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useAccountApi } from '../api/account-scope';
import { accountPath, nativeRequest, type AccountConfiguration } from '../api/accounts';
import { clearLiveCache, type LiveBootstrap, type ModelProfiles, type ModelProfile } from '../api/live-data';
import { useAlive, useResource } from './hooks';
import { AdvancedSettings, initialSettings, type SettingsDraft } from './AdvancedSettings';
import { useFeedback, Button, Dialog, Icon, Notice, Switch } from './ui';
import { resultNotice } from './model';
import type { Theme } from '../preferences';
import './settings-fidelity.css';

type SettingsProps = {
  tab: string; data: LiveBootstrap | null; refresh: () => Promise<void>;
  theme: Theme; setTheme: (theme: Theme) => void;
  navigate: (page: 'schedules' | 'runtime' | 'accounts') => void;
};
type SpeechProjection = {
  status: 'configured' | 'missing' | 'unavailable' | 'invalid';
  scope: 'host' | 'account'; enabled: boolean; accountEnabled: boolean;
  recognitionModel: string; speechModel: string;
};
type SettingsConfiguration = LiveBootstrap['config'] & { speech?: SpeechProjection };
type ManagedConfiguration = AccountConfiguration & Partial<SettingsConfiguration> & { configVersion?: string };
type SaveResult = { configVersion?: string; modelProfiles?: ModelProfiles; offline?: LiveBootstrap['offline'] };
type ModelResult = { models?: string[]; catalogUnavailable?: boolean; reply?: string; description?: string; ok?: boolean };
type SaveSection = 'model' | 'abilities' | 'advanced';
const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right);
const settingsError = (cause: unknown) => {
  const message = cause instanceof Error ? cause.message : '设置操作失败，请重试';
  return message === 'revision_conflict' ? '配置已发生变化，本次没有覆盖新数据；请重新读取后编辑。' : message;
};
const modelFields = (value: SettingsDraft) => [value.profile, value.model, value.vision.model, value.searchModel, value.searchEndpoint, value.imageModel];
const fallbackProfiles = (data: LiveBootstrap): ModelProfiles => data.config.modelProfiles || {
  active: 'deepseek', models: { deepseek: data.config.model || '', kouri: '' },
  kouri: { baseUrl: 'https://api.kouri.chat/v1', keyConfigured: false, maskedKey: '', keyRevision: 'initial' },
};

// Shell owns the topbar; settings owns its actions. No second toolbar in content.
function SettingsActions({ children, navigate }: { children?: ReactNode; navigate: SettingsProps['navigate'] }) {
  const [target, setTarget] = useState<HTMLElement | null>(null);
  useEffect(() => { setTarget(document.getElementById('page-bar-actions')); }, []);
  return target ? createPortal(<><div className="rs-topbar-actions settings-fidelity-actions">{children}</div>
    <Button className="runtime-destination" onClick={() => navigate('runtime')}>运行记录</Button></>, target) : null;
}

function QuietMenu({ label, children }: { label: string; children: ReactNode }) {
  const menu = useRef<HTMLDetailsElement>(null);
  return <details className="quiet-menu rs-quiet-menu" ref={menu}
    onKeyDown={event => { if (event.key === 'Escape' && menu.current) { menu.current.open = false; menu.current.querySelector('summary')?.focus(); } }}>
    <summary aria-label={label} title={label}><Icon name="more" /></summary>
    <div className="quiet-menu-items" onClick={event => {
      if ((event.target as HTMLElement).closest('button:not(:disabled)') && menu.current) {
        menu.current.open = false;
        menu.current.querySelector('summary')?.focus();
      }
    }}>{children}</div>
  </details>;
}

function Row({ label, children, htmlFor }: { label: string; children: ReactNode; htmlFor?: string }) {
  return <div className="rs-row">{htmlFor ? <label htmlFor={htmlFor}>{label}</label> : <span className="rs-label">{label}</span>}
    <div className="rs-control">{children}</div></div>;
}
function ModelField({ label, value, change, placeholder = '输入模型 ID', disabled, readOnly, required, hint, list }: {
  label: string; value: string; change?: (value: string) => void; placeholder?: string;
  disabled?: boolean; readOnly?: boolean; required?: boolean; hint?: string; list?: string;
}) {
  const id = useId(), hintId = useId();
  return <label className="rs-model-field" htmlFor={id}><span>{label}</span>
    <input id={id} value={value} onChange={change ? event => change(event.target.value) : undefined}
      placeholder={placeholder} disabled={disabled} readOnly={readOnly || !change} required={required}
      spellCheck={false} autoComplete="off" list={list} title={hint} aria-describedby={hint ? hintId : undefined} />
    {hint && <small id={hintId} className="rs-field-note">{hint}</small>}
  </label>;
}
function SpeechFields({ config }: { config: Partial<SettingsConfiguration> }) {
  const speech = config.speech;
  const available = speech?.status === 'configured';
  const source = speech?.scope === 'account' ? '当前账号语音配置' : '本机语音配置';
  const placeholder = speech?.status === 'missing' ? source + '不存在' : speech?.status === 'invalid' ? source + '无法读取' : '当前接口未提供语音配置';
  const hint = available ? source + '只读 · ' + (speech?.enabled && speech?.accountEnabled ? '配置开关已启用' : '已配置，未启用') : placeholder;
  return <>
    <ModelField label="语音识别模型" value={speech?.recognitionModel || ''} readOnly disabled={!available} placeholder={placeholder} hint={hint} />
    <ModelField label="语音合成模型" value={speech?.speechModel || ''} readOnly disabled={!available} placeholder={placeholder} hint={hint} />
  </>;
}
function Appearance({ theme, setTheme }: Pick<SettingsProps, 'theme' | 'setTheme'>) {
  return <section className="rs-section"><h2>界面主题</h2>
    <div className="rs-theme-options" role="group" aria-label="界面外观">
      {(['light', 'dark'] as const).map(value => <button type="button" key={value}
        className={'rs-theme-choice ' + (theme === value ? 'selected' : '')} aria-pressed={theme === value} onClick={() => setTheme(value)}>
        <span className={'rs-theme-swatch rs-theme-' + value} aria-hidden="true"><i /><b /><em /></span>
        <span>{value === 'light' ? '浅色' : '深色'}</span>
        {theme === value ? <Icon name="check" /> : <span className="rs-theme-check-space" />}
      </button>)}
    </div>
    {theme === 'system' && <p className="rs-contract-note">当前跟随系统外观</p>}
  </section>;
}

export function Settings(props: SettingsProps) {
  const { accountId } = useAccountApi();
  if (props.data) return <SettingsForm key={accountId || 'legacy'} {...props} data={props.data} />;
  if (props.tab === 'appearance') return <section className="refined-settings settings-fidelity rs-tab-appearance">
    <SettingsActions navigate={props.navigate}><QuietMenu label="外观操作"><Button onClick={() => props.setTheme('system')}>跟随系统</Button></QuietMenu></SettingsActions>
    <Appearance theme={props.theme} setTheme={props.setTheme} />
  </section>;
  if (props.tab === 'data') return <section className="refined-settings settings-fidelity rs-tab-data">
    <SettingsActions navigate={props.navigate} /><DataSettings navigate={props.navigate} data={null} unsaved={0} />
  </section>;
  return <ManagedSetup key={accountId || 'legacy'} {...props} />;
}

function SettingsForm({ data, tab, refresh, navigate, theme, setTheme }: SettingsProps & { data: LiveBootstrap }) {
  const { accountId, writeControl } = useAccountApi();
  const alive = useAlive();
  const form = useRef<HTMLFormElement>(null);
  const saving = useRef(false);
  const [profiles, setProfiles] = useState(() => fallbackProfiles(data));
  const [baseline, setBaseline] = useState(() => initialSettings(data, profiles));
  const [draft, setDraft] = useState(baseline);
  const [version, setVersion] = useState(data.configVersion);
  const observedVersion = useRef(data.configVersion);
  const [advanced, setAdvanced] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const setNotice = useFeedback();
  const [apiKey, setApiKey] = useState('');
  const [searchKey, setSearchKey] = useState('');
  const [removeSearchKey, setRemoveSearchKey] = useState(false);
  const [clearKey, setClearKey] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [visionModels, setVisionModels] = useState<string[]>([]);
  const [catalog, setCatalog] = useState<'reply' | 'vision' | null>(null);
  const [chosenModel, setChosenModel] = useState('');
  const [modelDrafts, setModelDrafts] = useState(profiles.models);
  const profileId = useId(), keyId = useId(), replyList = useId(), visionList = useId();
  const loadCredentials = useCallback((signal: AbortSignal) => accountId
    ? nativeRequest<ManagedConfiguration>(accountPath(accountId, 'configuration'), undefined, signal)
    : Promise.resolve(null), [accountId]);
  const credentials = useResource(loadCredentials);
  const config = data.config as SettingsConfiguration;
  const modelDirty = !same(modelFields(draft), modelFields(baseline)) || !!apiKey.trim() || !!searchKey || removeSearchKey;
  const abilityDirty = draft.vision.enabled !== baseline.vision.enabled || draft.onlineLookupEnabled !== baseline.onlineLookupEnabled;
  const disabled = busy || data.readOnly;

  // A new server revision must never silently discard an unsaved page or dialog.
  useEffect(() => {
    if (data.configVersion === version) { observedVersion.current = data.configVersion; return; }
    if (data.configVersion === observedVersion.current || busy || advanced || modelDirty || abilityDirty) return;
    observedVersion.current = data.configVersion;
    const currentProfiles = fallbackProfiles(data), current = initialSettings(data, currentProfiles);
    setProfiles(currentProfiles); setModelDrafts(currentProfiles.models);
    setBaseline(current); setDraft(current); setVersion(data.configVersion);
  }, [data, version, busy, advanced, modelDirty, abilityDirty]);

  function switchProfile(profile: ModelProfile) {
    setModelDrafts(current => ({ ...current, [draft.profile]: draft.model }));
    setDraft(current => ({ ...current, profile, model: modelDrafts[profile] }));
    setApiKey(''); setModels([]); setError(''); setNotice('');
  }
  function resetPage() {
    if (tab === 'abilities') setDraft(current => ({ ...current, onlineLookupEnabled: baseline.onlineLookupEnabled,
      vision: { ...current.vision, enabled: baseline.vision.enabled } }));
    else {
      setDraft(current => ({ ...current, profile: baseline.profile, model: baseline.model,
        searchModel: baseline.searchModel, searchEndpoint: baseline.searchEndpoint, imageModel: baseline.imageModel,
        vision: { ...current.vision, model: baseline.vision.model } }));
      setModelDrafts(profiles.models); setApiKey(''); setSearchKey(''); setRemoveSearchKey(false);
    }
    setError(''); setNotice('');
  }
  function nextSettings(section: SaveSection, advancedDraft?: SettingsDraft): SettingsDraft {
    if (section === 'advanced' && advancedDraft) return { ...baseline,
      pacing: advancedDraft.pacing, aggregation: advancedDraft.aggregation,
      contextLimit: advancedDraft.contextLimit, nativeReplyProbability: advancedDraft.nativeReplyProbability };
    if (section === 'abilities') return { ...baseline, onlineLookupEnabled: draft.onlineLookupEnabled,
      vision: { ...baseline.vision, enabled: draft.vision.enabled } };
    return { ...baseline, profile: draft.profile, model: draft.model.trim(),
      searchModel: draft.searchModel.trim(), searchEndpoint: { ...draft.searchEndpoint, url: draft.searchEndpoint.url.trim() }, imageModel: draft.imageModel.trim(),
      vision: { ...baseline.vision, model: draft.vision.model.trim() } };
  }

  async function save(section: SaveSection, advancedDraft?: SettingsDraft) {
    if (saving.current || disabled) return;
    if (section === 'model' && !form.current?.reportValidity()) return;
    const next = nextSettings(section, advancedDraft);
    if (!next.model.trim()) { setError('请填写回复模型 ID'); return; }
    if (next.vision.enabled && !next.vision.model.trim()) { setError('请先在模型配置中保存识图模型 ID'); return; }
    saving.current = true; setBusy(true); setError(''); setNotice('');
    let credentialSaved = false;
    try {
      let saveVersion = version;
      if (section === 'model' && apiKey.trim()) {
        if (accountId) {
          // The existing stopped-account endpoint changes the route too. Its
          // returned revision, not an unrelated newer read, guards the next write.
          const current = await nativeRequest<ManagedConfiguration>(accountPath(accountId, 'configuration'), {
            profile: next.profile, model: next.model, apiKey: apiKey.trim(), configVersion: version,
          });
          credentialSaved = true;
          if (!alive.current) return;
          setApiKey(''); clearLiveCache();
          if (!current.configVersion) throw new Error('账号接口尚未返回配置版本，请重新读取后再保存其余设置');
          saveVersion = current.configVersion;
          setVersion(saveVersion);
          if (current.modelProfiles) setProfiles(current.modelProfiles);
          setBaseline(previous => ({ ...previous, profile: next.profile, model: next.model }));
        } else {
          const current = await writeControl<ModelProfiles>({ op: 'model_key', action: 'save', keyRevision: profiles.kouri.keyRevision, apiKey: apiKey.trim() });
          credentialSaved = true;
          if (!alive.current) return;
          setApiKey(''); setProfiles(current);
        }
      }
      if (!alive.current) return;
      const { searchEndpoint, onlineLookupEnabled, ...shared } = next;
      const result = await writeControl<SaveResult>({ op: 'settings', configVersion: saveVersion, ...shared,
        ...(section === 'model' && !same(searchEndpoint, baseline.searchEndpoint) ? { searchEndpoint } : {}),
        ...(section === 'abilities' && onlineLookupEnabled !== baseline.onlineLookupEnabled ? { onlineLookupEnabled } : {}),
      });
      if (!alive.current) return;
      setBaseline(next);
      setDraft(current => section === 'model' ? { ...current, profile: next.profile, model: next.model,
        searchModel: next.searchModel, searchEndpoint: next.searchEndpoint, imageModel: next.imageModel, vision: { ...current.vision, model: next.vision.model } }
        : section === 'abilities' ? { ...current, onlineLookupEnabled: next.onlineLookupEnabled, vision: { ...current.vision, enabled: next.vision.enabled } }
          : { ...current, pacing: next.pacing, aggregation: next.aggregation,
            nativeReplyProbability: next.nativeReplyProbability, contextLimit: next.contextLimit });
      setVersion(result.configVersion || saveVersion);
      if (section === 'model' && (searchKey || removeSearchKey) && next.searchEndpoint.protocol !== 'kouri') {
        try {
          await writeControl({ op: 'search_key', url: next.searchEndpoint.url,
            keyRevision: config.searchCredential?.keyRevision || 'initial', apiKey: removeSearchKey ? '' : searchKey });
          if (!alive.current) return;
          setSearchKey(''); setRemoveSearchKey(false);
        } catch (cause) {
          if (alive.current) { setError('模型配置已保存，搜索密钥未确认保存。' + settingsError(cause)); await refresh(); }
          return;
        }
      }
      if (result.modelProfiles) { setProfiles(result.modelProfiles); setModelDrafts(result.modelProfiles.models); }
      setNotice(resultNotice(result)); setAdvanced(false);
      await refresh();
      if (alive.current && accountId && credentialSaved) await credentials.refresh();
    } catch (cause) {
      if (alive.current) {
        setError((credentialSaved ? 'API Key 已保存；其余设置未确认保存：' : '') + settingsError(cause));
        if (credentialSaved) {
          await refresh();
          if (alive.current && accountId) await credentials.refresh();
        }
      }
    } finally { saving.current = false; if (alive.current) setBusy(false); }
  }

  async function modelAction(op: 'models' | 'vision_models' | 'model_test' | 'vision_test') {
    if (saving.current || disabled) return;
    saving.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const vision = op.startsWith('vision');
      const result = await writeControl<ModelResult>({ op, profile: draft.profile, model: vision ? draft.vision.model : draft.model });
      if (!alive.current) return;
      if (result.models) {
        const choices = [...new Set([vision ? draft.vision.model : draft.model, ...result.models].filter(Boolean))];
        if (vision) setVisionModels(choices); else setModels(choices);
        setChosenModel(vision ? draft.vision.model : draft.model);
        setCatalog(vision ? 'vision' : 'reply');
        setNotice(result.catalogUnavailable ? '模型目录暂不可用，仍可手动填写模型 ID' : '已读取模型目录；支持情况以服务端为准');
      } else setNotice(result.description || result.reply || (result.ok ? '检查通过' : '接口已返回结果'));
    } catch (cause) { if (alive.current) setError(settingsError(cause)); }
    finally { saving.current = false; if (alive.current) setBusy(false); }
  }

  async function removeKey() {
    if (saving.current || disabled) return;
    saving.current = true; setBusy(true); setError('');
    try {
      const result = await writeControl<ModelProfiles>({ op: 'model_key', action: 'delete', keyRevision: profiles.kouri.keyRevision });
      if (!alive.current) return;
      setProfiles(result); setApiKey(''); setClearKey(false); setNotice(resultNotice(result));
      await refresh();
    } catch (cause) { if (alive.current) setError(settingsError(cause)); }
    finally { saving.current = false; if (alive.current) setBusy(false); }
  }

  const keyConfigured = draft.profile === 'kouri' ? profiles.kouri.keyConfigured : credentials.data?.deepseek.keyConfigured;
  const keyLocked = !accountId && profiles.active === 'kouri';
  const editable = tab === 'model' || tab === 'abilities';
  return <section className={'refined-settings settings-fidelity rs-tab-' + tab}>
    <SettingsActions navigate={navigate}>
      {editable && <>
        <Button icon="settings" disabled={disabled} aria-haspopup="dialog" onClick={() => { setError(''); setAdvanced(true); }}>高级设置</Button>
        <Button className="primary" disabled={disabled || !(tab === 'model' ? modelDirty : abilityDirty)} onClick={() => void save(tab === 'model' ? 'model' : 'abilities')}>保存</Button>
        <QuietMenu label="更多设置操作">
          {tab === 'model' && <>
            <Button disabled={disabled} onClick={() => void modelAction('models')}>读取可用模型</Button>
            <Button disabled={disabled} onClick={() => void modelAction('vision_models')}>读取识图模型</Button>
            <Button disabled={disabled || !draft.model.trim()} onClick={() => void modelAction('model_test')}>测试连接</Button>
            <Button disabled={disabled || !draft.vision.model.trim()} onClick={() => void modelAction('vision_test')}>测试识图</Button>
          </>}
          <Button disabled={busy} onClick={resetPage}>重置本页</Button>
          <Button disabled={busy} onClick={() => void refresh()}>重新读取</Button>
          {tab === 'model' && draft.profile === 'kouri' && <Button className="danger"
            disabled={disabled || !profiles.kouri.keyConfigured || profiles.active === 'kouri'}
            title={profiles.active === 'kouri' ? '当前方案正在使用此 Key，不能清除' : undefined}
            onClick={() => { setError(''); setClearKey(true); }}>清除 API Key</Button>}
        </QuietMenu>
      </>}
      {tab === 'appearance' && <QuietMenu label="外观操作"><Button onClick={() => setTheme('system')}>跟随系统</Button></QuietMenu>}
    </SettingsActions>
    <Notice error={error} />
    {!busy && (modelDirty || abilityDirty || advanced) && version !== data.configVersion && data.configVersion !== observedVersion.current &&
      <Notice>服务端配置已变化。当前草稿已保留；保存会核对版本，重置本页后可重新读取。</Notice>}
    {tab === 'appearance' ? <Appearance theme={theme} setTheme={setTheme} />
      : tab === 'data' ? <DataSettings navigate={navigate} data={data} unsaved={Number(modelDirty) + Number(abilityDirty)} />
        : tab === 'abilities' ? <>
          <section className="rs-section"><h2>对话能力</h2><div className="rs-group">
            <Row label="识图"><Switch label="识图" checked={draft.vision.enabled} disabled={disabled}
              onChange={enabled => setDraft(current => ({ ...current, vision: { ...current.vision, enabled } }))} /></Row>
          </div></section>
          <section className="rs-section"><h2>自动任务</h2><div className="rs-group">
            <Row label="定时任务"><button type="button" className="link-button rs-destination" onClick={() => navigate('schedules')}>管理任务<Icon name="arrow" /></button></Row>
          </div></section>
          <details className="rs-disclosure"><summary><span>更多能力</span><Icon name="chevron" /></summary>
            <div className="rs-disclosure-body">
              <Row label="联网搜索"><Switch label="联网搜索" checked={draft.onlineLookupEnabled} disabled={disabled || !config.searchEndpoint}
                onChange={onlineLookupEnabled => setDraft(current => ({ ...current, onlineLookupEnabled }))} /></Row>
              <Row label="主动拉黑"><span className="rs-pending">未提供接口</span><Switch label="主动拉黑（未提供接口）" checked={false} disabled onChange={() => {}} /></Row>
              <Row label="全局定时任务开关"><span className="rs-pending">按任务管理</span><Switch label="全局定时任务开关（按任务管理）" checked={false} disabled onChange={() => {}} /></Row>
            </div>
          </details>
        </> : <form ref={form} className="rs-settings-form" onSubmit={event => { event.preventDefault(); void save('model'); }}>
          <section className="rs-section"><h2>API 配置方案</h2><div className="rs-group">
            <Row label="API 方案" htmlFor={profileId}><select id={profileId} value={draft.profile} disabled={disabled} onChange={event => switchProfile(event.target.value as ModelProfile)}>
              <option value="deepseek">DeepSeek</option><option value="kouri">Kouri</option>
            </select></Row>
            <Row label="API 地址"><span className="rs-endpoint">{draft.profile === 'kouri' ? profiles.kouri.baseUrl : 'https://api.deepseek.com'}</span></Row>
            {accountId || draft.profile === 'kouri' ? <Row label={keyConfigured ? '更换 API Key' : 'API Key'} htmlFor={keyId}>
              <input id={keyId} type="password" autoComplete="new-password" maxLength={512} value={apiKey}
                disabled={disabled || keyLocked || (!!accountId && !credentials.data)}
                placeholder={keyConfigured ? '已保存 · 留空保留' : '输入 API Key'}
                title={keyLocked ? '当前 Kouri 方案正在使用此 Key；需先保存为其他方案才能更换' : '留空保留现有 Key'}
                onChange={event => setApiKey(event.target.value)} />
            </Row> : <Row label="API Key"><span className="rs-value">沿用本机配置</span></Row>}
          </div><Notice error={credentials.error} retry={credentials.error ? () => void credentials.refresh() : undefined} /></section>
          <section className="rs-section"><h2>对话与理解</h2><div className="rs-model-grid">
            <ModelField label="回复模型" value={draft.model} required disabled={disabled} list={replyList}
              change={model => setDraft(current => ({ ...current, model }))} />
            <ModelField label="回退模型" value="" disabled placeholder="当前接口未提供" />
            <ModelField label="识图模型" value={draft.vision.model} required={baseline.vision.enabled} disabled={disabled} list={visionList}
              placeholder="输入 Kouri 识图模型 ID" change={model => setDraft(current => ({ ...current, vision: { ...current.vision, model } }))} />
            <ModelField label="提醒模型" value={baseline.model} readOnly hint="自动生成任务沿用已保存的回复模型。" />
          </div>
            <datalist id={replyList}>{models.map(model => <option key={model} value={model} />)}</datalist>
            <datalist id={visionList}>{visionModels.map(model => <option key={model} value={model} />)}</datalist>
          </section>
          <section className="rs-section"><h2>联网搜索</h2><div className="rs-group">
            <Row label="搜索服务"><select aria-label="搜索服务" value={draft.searchEndpoint.protocol} disabled={disabled || !config.searchEndpoint}
              onChange={event => {
                const protocol = event.target.value as SettingsDraft['searchEndpoint']['protocol'];
                setSearchKey(''); setRemoveSearchKey(false);
                setDraft(current => ({ ...current, searchEndpoint: { ...current.searchEndpoint, protocol } }));
              }}>
              <option value="kouri">Kouri</option><option value="chat">兼容 Chat Completions 的模型</option>
              <option value="http">结构化搜索 API</option>
            </select></Row>
            {draft.searchEndpoint.protocol !== 'kouri' && <>
              <ModelField label="请求地址" value={draft.searchEndpoint.url} required disabled={disabled} placeholder="完整端点地址"
                change={url => { setSearchKey(''); setRemoveSearchKey(false); setDraft(current => ({ ...current, searchEndpoint: { ...current.searchEndpoint, url } })); }} />
              <Row label="搜索 API Key"><input aria-label="搜索 API Key" type="password" autoComplete="new-password"
                disabled={disabled || removeSearchKey} maxLength={512} value={searchKey} onChange={event => setSearchKey(event.target.value)}
                placeholder={config.searchCredential?.keyConfigured && config.searchEndpoint?.url === draft.searchEndpoint.url ? '已保存 · 留空保留' : 'Bearer 密钥（可选）'} />
                {config.searchCredential?.keyConfigured && config.searchEndpoint?.url === draft.searchEndpoint.url &&
                  <label><input type="checkbox" disabled={disabled} checked={removeSearchKey} onChange={event => {
                    setRemoveSearchKey(event.target.checked); setSearchKey('');
                  }} />清除已保存的搜索密钥</label>}</Row>
              <ModelField label="请求参数（JSON）" value={draft.searchEndpoint.params} disabled={disabled} placeholder="{}"
                change={params => setDraft(current => ({ ...current, searchEndpoint: { ...current.searchEndpoint, params } }))} />
            </>}
            {draft.searchEndpoint.protocol !== 'http' && <ModelField label="搜索模型" value={draft.searchModel}
              disabled={disabled} change={searchModel => setDraft(current => ({ ...current, searchModel }))} />}
          </div></section>
          <section className="rs-section"><h2>语音与图像</h2><div className="rs-model-grid">
            <SpeechFields config={config} />
            <ModelField label="生图模型" value={draft.imageModel} disabled={disabled}
              hint="仅保存模型 ID；当前没有生图调用链路。" change={imageModel => setDraft(current => ({ ...current, imageModel }))} />
          </div>

          </section>
        </form>}
    {advanced && <AdvancedSettings value={baseline} save={next => save('advanced', next)} close={() => setAdvanced(false)} busy={busy} error={error} />}
    {clearKey && <Dialog title="清除 Kouri API Key？" submit="清除" busy={busy} onClose={() => setClearKey(false)} onSubmit={removeKey}>
      <p>只清除当前配置范围的 Kouri Key，不影响其他账号。</p><Notice error={error} />
    </Dialog>}
    {catalog && <Dialog title={catalog === 'vision' ? '可用识图模型' : '可用会话模型'} submit="选择" onClose={() => setCatalog(null)} onSubmit={() => {
      setDraft(current => catalog === 'vision' ? { ...current, vision: { ...current.vision, model: chosenModel } } : { ...current, model: chosenModel }); setCatalog(null);
    }}><label className="rs-model-field"><span>模型 ID</span><input value={chosenModel} list={catalog === 'vision' ? visionList : replyList} onChange={event => setChosenModel(event.target.value)} /></label></Dialog>}
  </section>;
}

// Before a first snapshot exists, use only the existing account-configuration API.
// Do not manufacture a bootstrap/configVersion or copy another account's defaults.
function ManagedSetup({ tab, refresh, navigate }: SettingsProps) {
  const { accountId } = useAccountApi();
  const alive = useAlive();
  const form = useRef<HTMLFormElement>(null);
  const saving = useRef(false);
  const load = useCallback((signal: AbortSignal) => accountId
    ? nativeRequest<ManagedConfiguration>(accountPath(accountId, 'configuration'), undefined, signal)
    : Promise.resolve(null), [accountId]);
  const resource = useResource(load);
  const [profile, setProfile] = useState<ModelProfile>('deepseek');
  const [models, setModels] = useState({ deepseek: '', kouri: '' });
  const [apiKey, setApiKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const setNotice = useFeedback();
  const [confirmReload, setConfirmReload] = useState(false);
  const profileId = useId(), keyId = useId();
  useEffect(() => {
    if (resource.data) { setProfile(resource.data.profile); setModels(resource.data.models); }
  }, [resource.data]);
  async function save() {
    if (!accountId || saving.current || !resource.data || !form.current?.reportValidity()) return;
    saving.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const result = await nativeRequest(accountPath(accountId, 'configuration'), {
        profile, model: models[profile].trim(), ...(apiKey.trim() ? { apiKey: apiKey.trim() } : {}),
        ...(resource.data.configVersion ? { configVersion: resource.data.configVersion } : {}),
      });
      if (!alive.current) return;
      setApiKey(''); setNotice(resultNotice(result)); clearLiveCache();
      await resource.refresh();
      if (alive.current) await refresh();
    } catch (cause) { if (alive.current) setError(settingsError(cause)); }
    finally { saving.current = false; if (alive.current) setBusy(false); }
  }
  async function reloadConfiguration() {
    if (saving.current) return;
    saving.current = true; setBusy(true); setConfirmReload(false); setError(''); setNotice(''); setApiKey('');
    try {
      await resource.refresh();
      if (alive.current) await refresh();
    } catch (cause) { if (alive.current) setError(settingsError(cause)); }
    finally { saving.current = false; if (alive.current) setBusy(false); }
  }
  const config = resource.data;
  const dirty = !!apiKey.trim() || !!config && (profile !== config.profile || !same(models, config.models));
  const requestReload = () => { if (dirty) setConfirmReload(true); else void reloadConfiguration(); };
  const disabled = busy || resource.loading || !config;
  return <section className={'refined-settings settings-fidelity rs-tab-' + tab}>
    <SettingsActions navigate={navigate}>
      {accountId && tab === 'model' && <Button className="primary" disabled={disabled || !models[profile].trim()} onClick={() => void save()}>保存</Button>}
      <QuietMenu label="更多设置操作"><Button disabled={busy || resource.loading} onClick={requestReload}>重新读取</Button></QuietMenu>
    </SettingsActions>
    <Notice error={error || resource.error} retry={resource.error && !busy ? requestReload : undefined} />
    <Notice>配置副本暂不可用{accountId ? '；可先保存账号 API 配置，其余设置在读取副本后编辑。' : '，请重新读取或启动服务后读取。'}</Notice>
    {accountId && tab === 'model' && <form ref={form} className="rs-settings-form" onSubmit={event => { event.preventDefault(); void save(); }}>
      <section className="rs-section"><h2>API 配置方案</h2><div className="rs-group">
        <Row label="API 方案" htmlFor={profileId}><select id={profileId} disabled={disabled} value={profile} onChange={event => { setProfile(event.target.value as ModelProfile); setApiKey(''); }}>
          <option value="deepseek">DeepSeek</option><option value="kouri">Kouri</option>
        </select></Row>
        <Row label="API 地址"><span className="rs-endpoint">{profile === 'kouri' ? 'https://api.kouri.chat/v1' : 'https://api.deepseek.com'}</span></Row>
        <Row label={config?.[profile].keyConfigured ? '更换 API Key' : 'API Key'} htmlFor={keyId}>
          <input id={keyId} type="password" autoComplete="new-password" maxLength={512} disabled={disabled} value={apiKey}
            placeholder={config?.[profile].keyConfigured ? '已保存 · 留空保留' : '输入 API Key'} onChange={event => setApiKey(event.target.value)} />
        </Row>
      </div></section>
      <section className="rs-section"><h2>对话与理解</h2><div className="rs-model-grid">
        <ModelField label="回复模型" value={models[profile]} required disabled={disabled} change={model => setModels(current => ({ ...current, [profile]: model }))} />
        <ModelField label="回退模型" value="" disabled placeholder="当前接口未提供" />
        <ModelField label="识图模型" value={config?.vision?.model || ''} readOnly placeholder="读取配置副本后编辑" />
        <ModelField label="搜索模型" value={config?.searchModel || ''} readOnly placeholder="读取配置副本后编辑" />
        <ModelField label="提醒模型" value={config ? config.models[config.profile] : ''} readOnly placeholder="沿用已保存的回复模型" />
      </div></section>
      <section className="rs-section"><h2>语音与图像</h2><div className="rs-model-grid">
        <SpeechFields config={config || {}} />
        <ModelField label="生图模型" value={config?.imageModel || ''} readOnly placeholder="读取配置副本后编辑" />
      </div></section>
    </form>}
    {confirmReload && <Dialog title="重新读取配置？" submit="重新读取" busy={busy} onClose={() => setConfirmReload(false)} onSubmit={reloadConfiguration}>
      <p className="dialog-note">未保存的模型和密钥输入将被丢弃。</p>
    </Dialog>}
  </section>;
}

function DataSettings({ navigate, data, unsaved }: { navigate: SettingsProps['navigate']; data: LiveBootstrap | null; unsaved: number }) {
  const { accountId, writeControl } = useAccountApi();
  const alive = useAlive(), working = useRef(false);
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [confirm, setConfirm] = useState(false);
  async function exportChanges() {
    if (working.current) return;
    working.current = true; setBusy(true); setError('');
    try {
      // The server removes credential payloads before export; never export UI drafts.
      const changes = await writeControl({ action: 'export' }, 'offline');
      if (!alive.current) return;
      const url = URL.createObjectURL(new Blob([JSON.stringify(changes, null, 2)], { type: 'application/json' }));
      const link = document.createElement('a'); link.href = url; link.download = 'AstraChat-本地修改.json';
      link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (cause) { if (alive.current) setError(settingsError(cause)); }
    finally { working.current = false; if (alive.current) setBusy(false); }
  }
  async function recover() {
    if (working.current) return;
    working.current = true; setBusy(true); setError('');
    try {
      await writeControl({ action: 'use_runtime', confirm: true }, 'offline');
      if (!alive.current) return;
      clearLiveCache(); setConfirm(false); window.dispatchEvent(new Event('console-replica-replaced'));
    } catch (cause) { if (alive.current) setError(settingsError(cause)); }
    finally { working.current = false; if (alive.current) setBusy(false); }
  }
  return <>
    <Notice error={error} />
    <section className="rs-section"><h2>当前数据</h2><div className="rs-group">
      <Row label="数据归属"><span className="rs-value">{accountId ? '当前独立账号' : '原有微信配置'}</span></Row>
      <Row label="当前副本"><span className="rs-value">{!data ? '暂不可用' : data.readOnly ? '只读副本' : data.offline?.online ? '在线同步' : '离线编辑'}</span></Row>
      <Row label="待保存页面"><span className="rs-value">{unsaved} 项</span></Row>
    </div></section>
    <section className="rs-section"><h2>导入与导出</h2><div className="rs-group">
      <Row label="本地修改"><button type="button" className="link-button" disabled={busy} onClick={() => void exportChanges()}>导出修改</button></Row>
      <Row label="恢复与导入"><QuietMenu label="恢复与导入">
        <Button disabled={busy} onClick={() => setConfirm(true)}>归档后重新读取</Button>
        <Button disabled={busy} onClick={() => navigate('accounts')}>导入已有账号</Button>
      </QuietMenu></Row>
    </div></section>
    <details className="rs-disclosure"><summary><span>删除所有数据</span><span className="rs-pending">未提供接口</span><Icon name="chevron" /></summary>
      <div className="rs-disclosure-body"><Button className="danger" disabled>删除我的所有数据</Button></div>
    </details>
    {confirm && <Dialog title="归档修改并重新读取？" busy={busy} submit="归档并重新读取" onClose={() => setConfirm(false)} onSubmit={recover}>
      <p>先归档当前范围的本地副本，再读取服务端版本；待应用修改不会继续自动提交。尚未保存的页面输入不在归档中。</p><Notice error={error} />
    </Dialog>}
  </>;
}
