import type { LiveDetail, LiveSession } from '../api/live-data';
import type { NativeRuntime } from '../api/accounts';
import type { Entry } from '../api/feature-types';

export type Page = 'home' | 'accounts' | 'context' | 'memory' | 'worldbook' | 'personas' | 'schedules' | 'settings' | 'runtime';
export type Contact = { id: string; peerId: string; name: string; kind: 'private' | 'group'; enabled: boolean; registered?: boolean };
export type Launcher = {
  startupError?: string;
  reason?: string;
  stage: string;
  message: string;
  connected: boolean;
  active: boolean;
  canStart: boolean;
  canReconnect: boolean;
  needsCleanup?: boolean;
  heartbeatAt?: number;
  voice?: { enabled?: boolean; asr?: string; tts?: string };
  steps?: { id?: string; title: string; state: string; message?: string }[];
};
export type FeedbackTone = 'success' | 'warning' | 'error';

const pages = new Set<Page>(['home', 'accounts', 'context', 'memory', 'worldbook', 'personas', 'schedules', 'settings', 'runtime']);

export function resolveRoute(hash: string) {
  const [raw, search = ''] = hash.replace(/^#\/?/, '').split('?');
  const aliases: Record<string, Page> = { 'model-settings': 'settings', reminders: 'schedules', contacts: 'context' };
  const page = aliases[raw] || (pages.has(raw as Page) ? raw as Page : 'home');
  const params = new URLSearchParams(search);
  return { page, accountId: params.get('accountId') || null, peerId: params.get('peerId'), kind: params.get('kind') };
}

export function routeHash(page: Page, accountId: string | null, contact?: Pick<Contact, 'peerId' | 'kind'> | null) {
  const query = new URLSearchParams();
  if (accountId) query.set('accountId', accountId);
  if (contact) {
    query.set('kind', contact.kind);
    query.set('peerId', contact.peerId);
  }
  return '#/' + page + (query.size ? '?' + query.toString() : '');
}

export const contactKey = (contact: Pick<Contact, 'peerId' | 'kind'>) => JSON.stringify([contact.kind, contact.peerId]);

export function directoryContacts(contacts: Contact[], sessions: LiveSession[]): Contact[] {
  const result = new Map(contacts.map(c => [contactKey(c), { ...c, registered: true }]));
  for (const s of sessions) {
    if (s.peerId && !result.has(contactKey({ peerId: s.peerId, kind: s.kind }))) {
      result.set(contactKey({ peerId: s.peerId, kind: s.kind }), {
        id: s.id,
        peerId: s.peerId,
        name: s.peerLabel,
        kind: s.kind,
        enabled: false,
        registered: false,
      });
    }
  }
  return [...result.values()];
}

export function sessionForContact(sessions: LiveSession[], contact: Contact | null, personaId: string) {
  return sessions.find(s => contact && s.peerId === contact.peerId && s.kind === contact.kind && s.personaId === personaId);
}

export function worldbookRequest(contact: Contact, personaId: string, revision?: number, entries?: Entry[]) {
  return {
    op: 'features',
    scope: { channel: 'native', kind: contact.kind, peerId: contact.peerId },
    personaId,
    ...(entries ? { action: 'worldbook', revision, entries } : {}),
  };
}

export const clearRequest = (detail: LiveDetail, backup: boolean) => ({
  op: 'context',
  id: detail.session.id,
  version: detail.session.version,
  action: 'clear',
  backup,
});

export class RequestScope {
  private sequence = 0;
  begin() { return ++this.sequence; }
  current(value: number) { return value === this.sequence; }
  invalidate() { ++this.sequence; }
}

type ResultShape = {
  offline?: { online?: boolean; pending?: number };
  applicationState?: string;
  application_state?: string;
  application?: string | { state?: string };
  saved?: boolean;
  pending?: boolean;
  restart_required?: boolean;
  message?: string;
} | null;

export function resultFeedback(result: unknown, success = '配置已保存'): { text: string; tone: FeedbackTone } {
  const r = result as ResultShape;
  const state = r?.applicationState || r?.application_state || (typeof r?.application === 'string' ? r.application : r?.application?.state);
  if (r?.saved === false) {
    return {
      text: r.message || (r.restart_required || state === 'restart_required' ? '尚未保存，请先停止机器人，再重试此操作' : '尚未保存，请刷新状态后重试'),
      tone: 'warning',
    };
  }
  if (state === 'configuration_conflict') return { text: '联系人配置不一致，请先检查运行配置', tone: 'warning' };
  if (r?.offline && (!r.offline.online || r.offline.pending)) return { text: '已保存到本机，待同步生效', tone: 'warning' };
  if (r?.restart_required || state === 'restart_required') return { text: '已保存，重启机器人后生效', tone: 'warning' };
  if (r?.pending || state === 'applying') return { text: '配置已保存，应用中', tone: 'warning' };
  if (state === 'failed') return { text: '已保存，但应用失败，请检查运行状态', tone: 'warning' };
  if (state === 'saved') return { text: '配置已保存', tone: 'success' };
  return { text: success, tone: 'success' };
}

export function resultNotice(result: unknown, success = '配置已保存'): string {
  return resultFeedback(result, success).text;
}

const stageNames: Record<string, string> = {
  starting: '正在启动',
  waiting_for_wechat: '等待微信登录',
  ready: '机器人运行中',
  running: '机器人运行中',
  degraded: '需要重新连接',
  reconnecting: '正在重新连接',
  switching: '正在切换账号',
  stopping: '正在停止',
  stopped: '机器人已停止',
  failed: '启动未完成',
  stop_failed: '停止未完成',
};

export function runtimeView(accountId: string | null, launcher: Launcher | null, runtime?: NativeRuntime | null) {
  if (accountId) {
    const own = runtime?.account_id === accountId || runtime?.target_account_id === accountId;
    const stage = own ? runtime!.state : runtime ? 'stopped' : 'unknown';
    return {
      ready: own && (stage === 'ready' || stage === 'running') && runtime?.connection_state === 'connected',
      active: own && stage !== 'stopped',
      stage,
      label: stageNames[stage] || '状态未知',
      message: own ? runtime?.reason || '' : '',
      canStart: !!runtime && (!own || stage === 'stopped'),
      canReconnect: false,
    };
  }
  return {
    ready: launcher?.stage === 'ready' && launcher.connected,
    active: !!launcher?.active,
    stage: launcher?.stage || 'unknown',
    label: stageNames[launcher?.stage || ''] || '状态未知',
    message: launcher?.message || '',
    canStart: !!launcher?.canStart,
    canReconnect: !!launcher?.canReconnect,
  };
}
