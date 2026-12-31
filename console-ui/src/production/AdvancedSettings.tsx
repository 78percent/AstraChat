import { useEffect, useId, useRef, useState } from 'react';
import type { LiveBootstrap, ModelProfiles } from '../api/live-data';
import { settingsValues } from './form-values';
import { Button } from './ui';
import './settings-fidelity.css';

export type SettingsDraft = ReturnType<typeof settingsValues>;
export function initialSettings(data: LiveBootstrap, profiles: ModelProfiles) {
  return settingsValues(data, profiles);
}

type PacingField = [string, string, number, number, number];
const replyFields: PacingField[] = [
  ['max_bubbles', '最多气泡数', 1, 4, 1],
  ['max_characters', '回复字数上限', 1, 125, 1],
  ['first_delay_min', '首条最短等待（秒）', 0, 60, .5],
  ['first_delay_max', '首条最长等待（秒）', 0, 60, .5],
  ['interval_min', '气泡最短间隔（秒）', 0, 60, .5],
  ['interval_max', '气泡最长间隔（秒）', 0, 60, .5],
];
const frequencyFields: PacingField[] = [
  ['cooldown_seconds', '会话冷却（秒）', 0, 3600, 1],
  ['window_seconds', '频率窗口（秒）', 1, 3600, 1],
  ['max_rounds', '窗口内最多回复', 1, 100, 1],
];
const generationModels = ['回复模型', '回退模型', '识图模型', '搜索模型', '提醒模型'];
const generationNote = '生成参数沿用现有运行时设置，当前接口未提供读写。';
const formatNumeric = (value: number | null) => value !== null && Number.isFinite(value) ? String(value) : '';

function Parameter({ label, value, min, max, step = 1, disabled, change }: {
  label: string; value: number | null; min: number; max: number; step?: number;
  disabled?: boolean; change: (value: number) => void;
}) {
  const [text, setText] = useState(() => formatNumeric(value));
  useEffect(() => {
    const parsed = text.trim() === '' ? Number.NaN : Number(text);
    const propValid = value !== null && Number.isFinite(value);
    if (propValid && parsed !== value) {
      setText(String(value));
    } else if (!propValid && text.trim() !== '' && Number.isFinite(parsed)) {
      setText('');
    }
  }, [value]);
  return <label className="rs-parameter"><span>{label}</span>
    <input type="number" required min={min} max={max} step={step} disabled={disabled}
      value={text} onChange={event => {
        const nextText = event.target.value;
        setText(nextText);
        const trimmed = nextText.trim();
        change(trimmed === '' ? Number.NaN : Number(trimmed));
      }} />
  </label>;
}

// This dialog owns only the advanced draft. Cancel never changes the page draft,
// and Save must not commit unrelated, unsaved model/ability edits.
export function AdvancedSettings({ value, save, close, busy, error }: {
  value: SettingsDraft; save: (draft: SettingsDraft) => Promise<void>;
  close: () => void; busy: boolean; error: string;
}) {
  const [draft, setDraft] = useState(() => structuredClone(value));
  const [invalid, setInvalid] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId(), generationDescription = useId();
  useEffect(() => {
    const trigger = document.activeElement as HTMLElement | null;
    const element = dialog.current;
    element?.showModal();
    return () => { element?.close(); if (trigger?.isConnected) trigger.focus({ preventScroll: true }); };
  }, []);

  function pacingField([key, label, min, max, step]: PacingField) {
    return <Parameter key={key} label={label} min={min} max={max} step={step}
      value={Number(draft.pacing[key])}
      disabled={busy || (draft.aggregation.enabled && key.startsWith('first_delay'))}
      change={next => { setInvalid(''); setDraft(current => ({ ...current, pacing: { ...current.pacing, [key]: next } })); }} />;
  }

  function setAggregation(enabled: boolean) {
    setInvalid('');
    setDraft(current => {
      const next = { ...current, pacing: { ...current.pacing }, aggregation: { ...current.aggregation, enabled } };
      if (enabled) {
        const lo = Number(next.pacing.first_delay_min), hi = Number(next.pacing.first_delay_max);
        if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo < 0 || hi > 60 || hi < lo) {
          next.pacing.first_delay_min = value.pacing.first_delay_min;
          next.pacing.first_delay_max = value.pacing.first_delay_max;
        }
      } else {
        const { quiet_seconds: lo, max_seconds: hi } = next.aggregation;
        if (!Number.isFinite(lo) || !Number.isFinite(hi) || lo < .1 || hi > 120 || hi < lo) {
          next.aggregation.quiet_seconds = value.aggregation.quiet_seconds;
          next.aggregation.max_seconds = value.aggregation.max_seconds;
        }
      }
      return next;
    });
  }

  async function submit() {
    if (busy) return;
    const pacing = draft.pacing;
    const activeNumbers = [
      draft.contextLimit,
      ...(draft.nativeReplyProbability !== null ? [draft.nativeReplyProbability] : []),
      ...Object.entries(pacing)
        .filter(([key]) => !(draft.aggregation.enabled && key.startsWith('first_delay')))
        .map(([, val]) => Number(val)),
      ...(draft.aggregation.enabled ? [draft.aggregation.quiet_seconds, draft.aggregation.max_seconds] : []),
    ];
    if (activeNumbers.some(num => !Number.isFinite(num))) {
      setInvalid('请填写所有有效的数值参数'); return;
    }
    if (Number(pacing.interval_max) < Number(pacing.interval_min)) {
      setInvalid('气泡最长间隔不能小于最短间隔'); return;
    }
    if (!draft.aggregation.enabled && Number(pacing.first_delay_max) < Number(pacing.first_delay_min)) {
      setInvalid('首条最长等待不能小于最短等待'); return;
    }
    if (draft.aggregation.enabled && draft.aggregation.max_seconds < draft.aggregation.quiet_seconds) {
      setInvalid('最长聚合等待不能小于每条消息等待'); return;
    }
    setInvalid('');
    await save(draft);
  }

  return <dialog ref={dialog} className="rs-advanced-dialog settings-fidelity-dialog" aria-labelledby={heading}
    onCancel={event => { event.preventDefault(); if (!busy) close(); }}
    onClick={event => { if (event.target === event.currentTarget && !busy) close(); }}>
    <form className="rs-advanced-form" onSubmit={event => { event.preventDefault(); void submit(); }}>
      <header className="rs-advanced-heading"><h2 id={heading}>高级设置</h2>
        <button type="button" className="icon-button" aria-label="关闭高级设置" disabled={busy} onClick={close}>×</button>
      </header>
      <div className="rs-advanced-body">
        <section className="rs-section" aria-label="生成参数" title={generationNote} aria-describedby={generationDescription}><h2>生成参数</h2>
          <div className="rs-generation-scroll"><table className="rs-generation-table">
            <thead><tr><th scope="col">模型</th><th scope="col">温度</th><th scope="col">最小 Token</th><th scope="col">最大 Token</th></tr></thead>
            <tbody>{generationModels.map(label => <tr key={label}><th scope="row">{label}</th>
              {['温度', '最小 Token', '最大 Token'].map(parameter => <td key={parameter}>
                <input type="number" aria-label={label + parameter} disabled readOnly value="" placeholder="—"
                  title="当前配置接口未提供此生成参数，保留现有运行时设置" />
              </td>)}
            </tr>)}</tbody>
          </table></div>
          <p id={generationDescription} className="rs-field-note">{generationNote}</p>
        </section>
        <section className="rs-section"><h2>回复节奏</h2><div className="rs-parameter-grid">
          <Parameter label="回复率（%）" value={draft.nativeReplyProbability === null ? null : Math.round(draft.nativeReplyProbability * 100)}
            min={0} max={100} disabled={busy} change={next => { setInvalid(''); setDraft(current => ({ ...current, nativeReplyProbability: next / 100 })); }} />
          <Parameter label="最近对话轮数" value={draft.contextLimit} min={1} max={100} disabled={busy}
            change={next => { setInvalid(''); setDraft(current => ({ ...current, contextLimit: next })); }} />
          {replyFields.map(pacingField)}
        </div></section>
        <section className="rs-section"><h2>消息聚合与限频</h2>
          <label className="rs-advanced-switch"><span>消息聚合</span>
            <input type="checkbox" role="switch" checked={draft.aggregation.enabled} disabled={busy}
              onChange={event => setAggregation(event.target.checked)} />
          </label>
          <div className="rs-parameter-grid">
            <Parameter label="每条消息等待（秒）" value={draft.aggregation.quiet_seconds} min={.1} max={120} step={.1}
              disabled={busy || !draft.aggregation.enabled} change={next => { setInvalid(''); setDraft(current => ({ ...current, aggregation: { ...current.aggregation, quiet_seconds: next } })); }} />
            <Parameter label="最长聚合等待（秒）" value={draft.aggregation.max_seconds} min={.1} max={120} step={.1}
              disabled={busy || !draft.aggregation.enabled} change={next => { setInvalid(''); setDraft(current => ({ ...current, aggregation: { ...current.aggregation, max_seconds: next } })); }} />
            {frequencyFields.map(pacingField)}
          </div>
        </section>
      </div>
      <footer className="rs-advanced-footer">
        <p className="rs-advanced-status" role={invalid || error ? 'alert' : 'status'}>{invalid || error}</p>
        <Button disabled={busy} onClick={close}>取消</Button>
        <Button type="submit" className="primary" disabled={busy}>{busy ? '正在保存…' : '保存'}</Button>
      </footer>
    </form>
  </dialog>;
}
