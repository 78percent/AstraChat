import { useCallback, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import { useAccountApi } from '../api/account-scope';
import type { Features, Scheduled } from '../api/feature-types';
import { useAlive, useResource } from './hooks';
import { resultNotice } from './model';
import { useFeedback, Button, Dialog, Field, Icon, Notice, Switch } from './ui';
import './library-fidelity.css';

dayjs.extend(utc);
const repeats = { none: '仅一次', daily: '每天', weekly: '每周' };
const modes = { fixed: '固定文字', persona: '按人设生成' };
const weekdays = [{ value: 1, label: '一' }, { value: 2, label: '二' }, { value: 3, label: '三' }, { value: 4, label: '四' }, { value: 5, label: '五' }, { value: 6, label: '六' }, { value: 0, label: '日' }];
const runs: Record<string, string> = { preparing: '生成中', dispatching: '发送中', api_accepted: '微信接口已接受', failed: '执行失败', unknown: '结果待确认', missed: '已错过', cancelled: '已取消' };
const runReasons: Record<string, string> = {
  schedule_service_unavailable: '机器人尚未连接', schedule_target_unavailable: '发送对象未获授权',
  schedule_permission_revoked: '发送权限已撤销', schedule_generated_text_invalid: '生成内容不符合要求',
  schedule_configuration_changed: '生成期间配置已修改', scheduled_send_unavailable: '微信发送不可用',
  scheduled_send_rejected: '微信未接受发送', scheduled_send_unknown: '发送结果未确认',
  group_requires_mention: '旧版不支持群定时发送', schedule_timeout: '执行超时',
  schedule_paused: '定时任务已暂停', schedule_execution_failed: '生成或发送失败', schedule_interrupted: '执行已中断',
};
type Draft = { id?: string; originalAt?: string; targetId: string; content: string; mode: Scheduled['mode']; repeat: Scheduled['repeat']; date: string; time: string; enabled: boolean };
const beijing = (value: string | number) => dayjs(value).utcOffset(480);
// The task contract has no independent title. Do not imply that an editable name is persisted.
const taskName = (task: Pick<Scheduled, 'mode'>) => task.mode === 'fixed' ? '固定消息' : '按人设生成';
const taskRepeat = (task: Scheduled) => task.repeat === 'weekly'
  ? `每周${weekdays.find(day => day.value === beijing(task.at).day())?.label || ''}`
  : task.repeat === 'none' ? beijing(task.at).format('YYYY-MM-DD') : repeats[task.repeat];

function ScheduleEmpty({ children }: { children: string }) {
  return <div className="lib-empty"><Icon name="schedules" /><span>{children}</span></div>;
}

function TaskActions({ task, busy, edit, detail, remove }: { task: Scheduled; busy: boolean; edit: () => void; detail: () => void; remove: () => void }) {
  return <details className="quiet-menu" onBlur={event => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) event.currentTarget.open = false;
  }} onKeyDown={event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.currentTarget.open = false;
      event.currentTarget.querySelector('summary')?.focus();
    }
  }}>
    <summary aria-label={`任务操作：${taskName(task)}`} title="任务操作" aria-disabled={busy} onClick={event => { if (busy) event.preventDefault(); }}><Icon name="more" /></summary>
    <div className="quiet-menu-items" onClick={event => {
      if ((event.target as HTMLElement).closest('button')) event.currentTarget.closest('details')!.open = false;
    }}>
      <Button disabled={busy} onClick={edit}>编辑</Button>
      <Button disabled={busy} onClick={detail}>预览消息</Button>
      <Button className="danger" disabled={busy} onClick={remove}>删除</Button>
    </div>
  </details>;
}

export function Schedules({ tab }: { tab: string }) {
  const { writeControl } = useAccountApi();
  const alive = useAlive();
  const load = useCallback(() => writeControl<Features>({ op: 'features' }), [writeControl]);
  const resource = useResource(load, 10000);
  const [actionHost, setActionHost] = useState<HTMLElement | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editRevision, setEditRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const setNotice = useFeedback();
  const [remove, setRemove] = useState<{ task: Scheduled; revision: number } | null>(null);
  const [detail, setDetail] = useState<Scheduled | null>(null);
  const [preview, setPreview] = useState<string | null>(null);
  const data = resource.data;
  const deleted = tab === 'deleted';
  const tasks = data?.tasks.filter(task => task.deleted === deleted) || [];
  const targetLabel = (task: Pick<Scheduled, 'targetId'>) => data?.targets.find(target => target.id === task.targetId)?.label || '发送对象不可用';

  useEffect(() => { setActionHost(document.getElementById('page-bar-actions')); }, []);

  const write = async (payload: object, revision = data?.revision) => {
    setBusy(true);
    setError('');
    try {
      const result = await writeControl<Features>({ op: 'features', revision, ...payload });
      if (!alive.current) return false;
      resource.setData(result);
      const action = payload as { action?: string; enabled?: boolean; task?: Partial<Scheduled> };
      const enabled = action.action === 'scheduler' ? action.enabled : action.task?.enabled;
      const success = action.action === 'delete_task' ? '任务已删除' : action.action === 'restore_task' ? '任务已恢复' :
        action.action === 'scheduler' ? (enabled ? '定时任务已启动' : '定时任务已暂停') :
        enabled ? (result.schedulerEnabled ? '任务已启用' : '任务已保存，定时任务总开关未开启') : '任务已保存';
      setNotice(resultNotice(result, success));
      return true;
    } catch (e) { if (alive.current) setError((e as Error).message); return false; }
    finally { if (alive.current) setBusy(false); }
  };
  const open = (task?: Scheduled) => {
    if (!data || busy) return;
    setError('');
    setPreview(null);
    setEditRevision(data.revision);
    const at = task ? beijing(task.at) : dayjs().utcOffset(480).add(10, 'minute');
    setDraft({
      id: task?.id, originalAt: task?.at, targetId: task?.targetId || data.targets[0]?.id || '',
      mode: task?.mode || 'fixed', content: task?.content || '', repeat: task?.repeat || 'none',
      date: at.format('YYYY-MM-DD'), time: at.format('HH:mm'), enabled: task?.enabled ?? false,
    });
  };
  const updateDraft = (value: Partial<Draft>) => {
    setPreview(null);
    setDraft(current => current && ({ ...current, ...value }));
  };
  // Content-only edits must keep the exact timestamp: the backend uses it to retain nextRun.
  const taskValue = (value: Draft) => ({
    id: value.id, targetId: value.targetId, content: value.content,
    mode: value.mode, repeat: value.repeat, enabled: value.enabled,
    at: value.originalAt
      && value.date === beijing(value.originalAt).format('YYYY-MM-DD')
      && value.time === beijing(value.originalAt).format('HH:mm')
      ? value.originalAt : `${value.date}T${value.time}:00+08:00`,
  });
  const previewTask = async () => {
    if (!draft || !draft.content.trim() || !draft.targetId || !draft.date || !draft.time || busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await writeControl<{ text: string }>({ op: 'features', action: 'preview', task: taskValue(draft) });
      if (alive.current) setPreview(result.text);
    } catch (e) { if (alive.current) setError((e as Error).message); }
    finally { if (alive.current) setBusy(false); }
  };
  const selectWeekday = (day: number) => {
    if (!draft?.date) return;
    // A weekly task recurs on its start date's weekday; the API supports one day per task.
    const date = dayjs.utc(draft.date);
    updateDraft({ date: date.add((day - date.day() + 7) % 7, 'day').format('YYYY-MM-DD') });
  };

  return <>
    {actionHost && createPortal(<Button className="primary" icon="plus" disabled={!data || busy} onClick={() => open()}>新建任务</Button>, actionHost)}
    <section className="refined-schedules library-schedules">
      <Notice error={resource.error || (!(draft || remove) ? error : '')} retry={resource.error ? () => void resource.refresh() : undefined} />
      
      {!data ? <ScheduleEmpty>{resource.loading ? '读取定时任务…' : '任务数据不可用'}</ScheduleEmpty> : tab === 'runs' ? (
        data.runs.length ? <div className="lib-task-list library-run-list"><table className="library-run-table">
          <thead><tr><th scope="col">时间</th><th scope="col">状态</th><th scope="col">内容</th></tr></thead>
          <tbody>{data.runs.map(run => <tr key={run.id}>
            <td className="library-run-time"><time dateTime={new Date(run.at * 1000).toISOString()}>{beijing(run.at * 1000).format('YYYY-MM-DD HH:mm:ss')}</time></td>
            <td className="library-run-status">{run.reason ? runReasons[run.reason] || runs[run.status] || run.status : runs[run.status] || run.status}</td>
            <td className="production-run-text">{run.text || '—'}</td>
          </tr>)}</tbody>
        </table></div> : <ScheduleEmpty>暂无执行记录</ScheduleEmpty>
      ) : <>
        <div className="lib-schedule-toolbar">
          <span>{data.timezone === 'Asia/Shanghai' || !data.timezone ? '北京时间' : data.timezone}</span>
          {!deleted && <div className="lib-scheduler-control"><span>启用调度</span><Switch label="启用调度" checked={data.schedulerEnabled} disabled={busy} onChange={enabled => void write({ action: 'scheduler', enabled })} /></div>}
        </div>
        {!deleted && !data.deliveryReady && <Notice>微信未连接，任务实际发送状态以执行记录为准</Notice>}
        <div className="lib-task-list">
          {tasks.length ? <table className="lib-task-table">
            <thead><tr><th scope="col">时间</th><th scope="col">任务</th><th scope="col">发送对象</th><th scope="col"><span className="lib-accessible">启用</span></th><th scope="col"><span className="lib-accessible">操作</span></th></tr></thead>
            <tbody>{tasks.map(task => <tr key={task.id} className={task.enabled && !deleted ? '' : 'lib-task-paused'}>
              <td className="lib-task-time"><time dateTime={task.at}>{beijing(task.at).format('HH:mm')}</time><span>{taskRepeat(task)}</span></td>
              <td><button type="button" className="lib-task-name" disabled={busy} onClick={() => deleted ? setDetail(task) : open(task)}>{taskName(task)}</button><div className="lib-task-excerpt">{task.content}</div></td>
              <td className="lib-task-target"><span>{targetLabel(task)}</span><small>{modes[task.mode]}</small></td>
              <td className="lib-task-state">{deleted ? <span className="lib-status">已删除</span> : <Switch label={`启用任务 ${taskName(task)}`} checked={task.enabled} disabled={busy} onChange={enabled => void write({ action: 'save_task', task: { ...task, enabled } })} />}</td>
              <td className="lib-task-actions">{deleted ? <Button disabled={busy} onClick={() => void write({ action: 'restore_task', id: task.id })}>恢复</Button> : <TaskActions task={task} busy={busy} edit={() => open(task)} detail={() => setDetail(task)} remove={() => { setError(''); setRemove({ task, revision: data.revision }); }} />}</td>
            </tr>)}</tbody>
          </table> : <ScheduleEmpty>{deleted ? '暂无已删除任务' : '暂无定时任务'}</ScheduleEmpty>}
        </div>
      </>}
    </section>
    {draft && <Dialog className="library-dialog library-task-editor-dialog" title={draft.id ? '编辑任务' : '新建任务'} submit="保存任务" busy={busy} onClose={() => { setDraft(null); setError(''); }} onSubmit={async () => {
      if (await write({ action: 'save_task', task: taskValue(draft) }, editRevision)) setDraft(null);
    }}>
      <Notice error={error} />
      <div className="refined-schedules lib-task-dialog">
        <div className="fields">
          <Field label="任务名称"><input value={taskName(draft)} readOnly aria-readonly="true" title="当前接口不支持独立任务名称，按消息方式显示" /></Field>
          <Field label="发送对象"><select required value={draft.targetId} onChange={event => updateDraft({ targetId: event.target.value })}>
            {!draft.targetId && <option value="" disabled>请选择发送对象</option>}
            {draft.targetId && !data?.targets.some(target => target.id === draft.targetId) && <option value={draft.targetId} disabled>原发送对象（当前不可用）</option>}
            {data?.targets.map(target => <option key={target.id} value={target.id}>{target.label}</option>)}
          </select></Field>
        </div>
        <div className="fields">
          <Field label="重复"><select value={draft.repeat} onChange={event => updateDraft({ repeat: event.target.value as Draft['repeat'] })}>{Object.entries(repeats).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
          <Field label="时间 · 北京时间"><input type="time" required step={60} value={draft.time} onChange={event => updateDraft({ time: event.target.value })} /></Field>
        </div>
        <div className="lib-task-date"><Field label={draft.repeat === 'none' ? '日期' : '开始日期'}><input type="date" required value={draft.date} onChange={event => updateDraft({ date: event.target.value })} /></Field></div>
        {draft.repeat === 'weekly' && <fieldset className="lib-weekdays" title="每个任务每周执行一天，与开始日期保持一致">
          <legend>每周</legend>
          {weekdays.map(day => <label key={day.value}><input type="radio" name="library-task-weekday" aria-label={`星期${day.label}`} checked={!!draft.date && dayjs.utc(draft.date).day() === day.value} disabled={!draft.date} onChange={() => selectWeekday(day.value)} /><span>{day.label}</span></label>)}
        </fieldset>}
        <Field label="内容方式"><select value={draft.mode} onChange={event => updateDraft({ mode: event.target.value as Draft['mode'] })}>{Object.entries(modes).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
        <Field label={draft.mode === 'fixed' ? '消息内容' : '生成要求'}><textarea required maxLength={draft.mode === 'fixed' ? 125 : 800} value={draft.content} onChange={event => updateDraft({ content: event.target.value })} /></Field>
        <div className="lib-task-dialog-tools">
          <label className="lib-task-enabled"><input type="checkbox" checked={draft.enabled} onChange={event => updateDraft({ enabled: event.target.checked })} />启用任务</label>
          <Button disabled={busy || !draft.content.trim() || !draft.targetId || !draft.date || !draft.time} onClick={() => void previewTask()}>预览消息</Button>
        </div>
        {preview !== null && <div className="lib-message-preview"><span className="lib-preview-label">消息预览</span><div>{preview}</div><small>未发送</small></div>}
      </div>
    </Dialog>}
    {detail && <Dialog className="library-dialog" title={taskName(detail)} onClose={() => setDetail(null)}>
      <div className="refined-schedules lib-task-dialog">
        <div className="lib-task-detail-meta"><span>{targetLabel(detail)}</span><span>{taskRepeat(detail)} {beijing(detail.at).format('HH:mm')}</span></div>
        <div className="lib-message-preview"><span className="lib-preview-label">{detail.mode === 'persona' ? '生成要求' : '消息预览'}</span><div>{detail.content}</div><small>{detail.mode === 'persona' ? '未调用模型 · 未发送' : '未发送'}</small></div>
      </div>
    </Dialog>}
    {remove && <Dialog className="library-dialog" title="删除定时任务？" submit="删除" busy={busy} onClose={() => { setRemove(null); setError(''); }} onSubmit={async () => {
      if (await write({ action: 'delete_task', id: remove.task.id }, remove.revision)) setRemove(null);
    }}>
      <Notice error={error} /><div className="refined-schedules lib-delete-note">可在“已删除”中恢复</div>
    </Dialog>}
  </>;
}

