import { useCallback, useEffect, useRef, useState } from 'react';
import { useAccountApi } from '../api/account-scope';
import {
  lookupNativeError,
  nativeControl,
  nativeErrorMessage,
  type NativeRuntime,
} from '../api/accounts';
import { parseJsonSafe, resolveErrorMessage } from '../api/http';
import { useAlive, useResource } from './hooks';
import { runtimeView, type Launcher } from './model';
import { useFeedback, Button, Dialog, Icon, Notice } from './ui';
import { HomePortrait, useHomeGreeting } from './HomeArt';

const stepStateLabels: Record<string, string> = {
  done: '完成',
  active: '进行中',
  failed: '未完成',
  pending: '',
};

const startupLabels = [
  ['docker', '准备 Docker', 'Docker 已就绪'],
  ['astrbot', '启动回复服务', '回复服务已启动'],
  ['wechat_login', '检查微信登录', '微信账号已确认'],
  ['verify_heartbeat', '连接微信监听', '微信监听已连接'],
];

const voiceLabels: Record<string, string> = {
  ready: '已就绪',
  starting: '启动中',
  failed: '异常',
  closed: '已停止',
};

export function useRuntime(
  runtime: NativeRuntime | null,
  refreshAccounts: () => Promise<void>,
  accountError = '',
) {
  const { accountId, writeControl } = useAccountApi();
  const load = useCallback(async (signal: AbortSignal) => {
    if (accountId) return null;
    let response: Response;
    let data: Record<string, unknown> | null;
    try {
      response = await fetch('/api/launcher', {
        headers: { 'X-Console-Read': '1' },
        credentials: 'omit',
        cache: 'no-store',
        signal,
      });
      data = await parseJsonSafe<Record<string, unknown>>(response);
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') throw error;
      if (error instanceof DOMException && error.name === 'TimeoutError') {
        throw Error('请求超时，请稍后重试。');
      }
      throw Error('无法连接本机启动服务，请确认启动器正在运行。');
    }
    if (!response.ok) {
      throw Error(resolveErrorMessage(data, lookupNativeError, '无法连接本机启动服务，请稍后重试。'));
    }
    if (!data) throw Error('本机启动服务返回了异常响应，请刷新重试。');
    return data as unknown as Launcher;
  }, [accountId]);

  const resource = useResource(load, accountId ? 0 : 2000);
  const alive = useAlive();
  const [busy, setBusy] = useState('');
  const [operationError, setOperationError] = useState('');
  const [confirmation, setConfirmation] = useState<'stop' | 'switch' | null>(null);
  const readingError = accountId ? accountError : resource.error;
  const view = runtimeView(accountId, readingError ? null : resource.data, readingError ? null : runtime);
  const feedback = useFeedback();
  const requested = useRef('');

  useEffect(() => {
    if (!requested.current) return;
    if (view.ready && ['start', 'switch', 'reconnect'].includes(requested.current)) {
      feedback(requested.current === 'reconnect' ? '机器人已重新连接' : '机器人已启动', 'success');
      requested.current = '';
    } else if (view.stage === 'stopped' && requested.current === 'stop') {
      feedback('机器人已停止', 'success');
      requested.current = '';
    } else if (['failed', 'stop_failed'].includes(view.stage)) {
      requested.current = '';
    }
  }, [view.ready, view.stage, feedback]);

  const run = async (action: string) => {
    requested.current = action;
    setBusy(action);
    setOperationError('');
    try {
      if (accountId) {
        await nativeControl({ op: action, accountId });
        if (alive.current) await refreshAccounts();
      } else {
        const result = await writeControl<Launcher>({ action }, 'launcher');
        if (alive.current) resource.setData(result);
      }
      if (alive.current) setConfirmation(null);
    } catch (e) {
      requested.current = '';
      if (alive.current) setOperationError((e as Error).message);
    } finally {
      if (alive.current) setBusy('');
    }
  };

  const start = () => {
    if (accountId && runtime?.account_id && runtime.account_id !== accountId && runtime.state !== 'stopped') {
      setConfirmation('switch');
    } else {
      void run('start');
    }
  };

  return {
    ...view,
    launcher: readingError ? null : resource.data,
    managed: runtime,
    error: operationError || readingError,
    busy,
    run,
    start,
    confirmation,
    setConfirmation,
    refresh: accountId ? refreshAccounts : resource.refresh,
  };
}

export type RuntimeState = ReturnType<typeof useRuntime>;

export function RuntimeControls({ state }: { state: RuntimeState }) {
  return (
    <div className="actions">
      <Button
        icon="play"
        className="primary"
        onClick={state.start}
        disabled={!state.canStart || !!state.busy}
      >
        启动机器人
      </Button>
      <Button
        icon="refresh"
        onClick={() => void state.run('reconnect')}
        disabled={!state.canReconnect || !!state.busy}
      >
        重新连接
      </Button>
      <Button
        icon="stop"
        onClick={() => state.setConfirmation('stop')}
        disabled={(!state.active && !state.launcher?.needsCleanup) || !!state.busy}
      >
        停止机器人
      </Button>
    </div>
  );
}

export function RuntimeConfirmation({ state }: { state: RuntimeState }) {
  if (!state.confirmation) return null;
  const isSwitch = state.confirmation === 'switch';
  return (
    <Dialog
      title={isSwitch ? '停止当前账号并切换运行？' : '停止机器人？'}
      submit={isSwitch ? '切换运行' : '停止'}
      busy={!!state.busy}
      onClose={() => state.setConfirmation(null)}
      onSubmit={() => state.run(state.confirmation!)}
    >
      <p>
        {isSwitch
          ? '将停止当前运行账号，再启动所选账号。'
          : '停止微信监听及所属运行服务，保留配置和聊天记录。'}
      </p>
      <Notice error={state.error} />
    </Dialog>
  );
}

function visibleStartupSteps(state: RuntimeState) {
  if (state.launcher?.steps?.length === 4) return state.launcher.steps;
  // Older/managed endpoints may not publish individual boundaries. Unknown steps
  // remain pending; only a verified connected state can complete all four.
  return startupLabels.map(([id, title, message]) => ({
    id,
    title,
    state: state.ready ? 'done' : 'pending',
    message: state.ready ? message : '',
  }));
}

export function ProductionHome({ state, name }: { state: RuntimeState; name?: string }) {
  const [expanded, setExpanded] = useState(false);
  const [runtimeOpen, setRuntimeOpen] = useState(false);
  const greeting = useHomeGreeting();
  const startupFailed =
    !!state.launcher?.startupError ||
    ['failed', 'stop_failed'].includes(state.stage) ||
    (state.stage === 'stopped' && state.message.startsWith('启动未完成'));

  useEffect(() => {
    if (state.active || startupFailed) setExpanded(true);
    else if (state.stage === 'stopped') setExpanded(false);
  }, [state.active, state.stage, startupFailed]);

  const steps = visibleStartupSteps(state);
  const completed = steps.filter(step => step.state === 'done').length;
  const current = steps.findIndex(step => step.state === 'active' || step.state === 'failed');
  const percent = completed * 25;
  const starting = state.active && !state.ready && !['failed', 'stop_failed', 'stopping'].includes(state.stage);

  return (
    <section
      className={'home ' + (expanded ? 'startup-open ' : '') + (state.ready ? 'startup-complete' : '')}
      id="home-stage"
    >
      <div className="welcome">
        <div className="welcome-intro">
          <div className="hero-art">
            <HomePortrait />
          </div>
          <h1>
            {name && <span id="welcome-name">{name}，</span>}
            <span className="welcome-greeting">{greeting}</span>
          </h1>
        </div>
        <div className="launch-slot">
          <Button
            className="primary launch"
            icon={state.ready ? 'check' : 'play'}
            disabled={!!state.busy || (!state.canStart && !state.active)}
            onClick={() => {
              setExpanded(true);
              if (!state.active) state.start();
            }}
          >
            {state.busy
              ? '正在处理…'
              : state.ready
                ? '机器人运行中'
                : state.active
                  ? state.label
                  : '启动机器人'}
          </Button>
        </div>
      </div>

      {expanded && (
        <section className="startup-panel" id="startup-panel" aria-label="机器人启动进度" aria-busy={starting}>
          <div className="startup-status">
            <span id="startup-status-text" role="status" aria-live="polite">
              {state.ready ? '机器人已启动' : state.message ? nativeErrorMessage(state.message) : state.label}
            </span>
            <span id="startup-count">{current >= 0 ? current + 1 : completed} / 4</span>
          </div>
          <div
            className="startup-progress"
            role="progressbar"
            aria-label="启动进度"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={percent}
          >
            <div id="startup-progress-fill" style={{ width: percent + '%' }} />
          </div>
          <ol className="startup-steps">
            {steps.map((step, index) => (
              <li
                key={step.id || index}
                className={'startup-step ' + (step.state === 'active' ? 'current' : step.state)}
                aria-current={step.state === 'active' ? 'step' : undefined}
              >
                <span className="step-indicator">
                  <span className="step-number">{index + 1}</span>
                  <span className="step-spinner" />
                  <span className="step-check">
                    <Icon name="check" />
                  </span>
                </span>
                <div className="step-content">
                  <span className="step-title">{step.title}</span>
                  <span className="step-message">{step.message}</span>
                </div>
                <span className="step-state">{stepStateLabels[step.state]}</span>
              </li>
            ))}
          </ol>
          <Notice error={state.error} />
          <div className="startup-footer">
            <button type="button" className="link-button" onClick={() => setExpanded(false)}>
              收起启动进度
            </button>
            {state.canStart && (
              <Button icon="play" disabled={!!state.busy} onClick={state.start}>
                重新启动
              </Button>
            )}
          </div>
        </section>
      )}

      <div className="home-runtime-float">
        {runtimeOpen && (
          <section id="home-runtime-panel" className="home-runtime-panel" aria-label="运行状态">
            <div className="home-runtime-heading">
              <h2>运行状态</h2>
              <button
                type="button"
                className="icon-button"
                aria-label="关闭运行状态"
                onClick={() => setRuntimeOpen(false)}
              >
                <Icon name="close" />
              </button>
            </div>
            <div className="home-runtime-content">
              <RuntimePage state={state} />
            </div>
          </section>
        )}
        <button
          className="home-runtime-trigger"
          type="button"
          aria-expanded={runtimeOpen}
          aria-controls="home-runtime-panel"
          onClick={() => setRuntimeOpen(value => !value)}
        >
          <span className={'runtime-dot ' + (state.ready ? 'ready' : '')} />
          <Icon name="runtime" />
          <span>运行状态</span>
        </button>
      </div>

      {!expanded && (
        <Notice error={state.error || (startupFailed ? nativeErrorMessage(state.message) : '')} />
      )}
    </section>
  );
}

export function RuntimePage({ state }: { state: RuntimeState }) {
  return (
    <section className="refined-runtime">
      <div className="refined-runtime-status">
        <span className={'refined-runtime-dot ' + (state.ready ? 'active' : '')} />
        <h2>{state.label}</h2>
      </div>
      <Notice error={state.error} />
      {!state.ready && nativeErrorMessage(state.message) !== state.label && (
        <p className="runtime-server-message">{nativeErrorMessage(state.message)}</p>
      )}
      <div className="refined-runtime-rows">
        <div className="setting-row">
          <span>微信监听</span>
          <span>{state.ready ? '已连接' : '未确认连接'}</span>
        </div>
        <div className="setting-row">
          <span>最近心跳</span>
          <span>
            {state.launcher?.heartbeatAt
              ? new Date(state.launcher.heartbeatAt * 1000).toLocaleString()
              : '—'}
          </span>
        </div>
        {state.launcher?.voice &&
          Object.entries(state.launcher.voice)
            .filter(([k]) => k !== 'enabled')
            .map(([key, value]) => (
              <div className="setting-row" key={key}>
                <span>{key === 'asr' ? '语音识别' : '语音合成'}</span>
                <span>{typeof value === 'string' ? voiceLabels[value] || '—' : '—'}</span>
              </div>
            ))}
      </div>
      <RuntimeControls state={state} />
    </section>
  );
}
