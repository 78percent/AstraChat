import { lookupNativeError } from '../api/accounts';
import { parseJsonSafe, resolveErrorMessage } from '../api/http';
import type { Contact } from './model';

export type ContactDetection = { scanned: boolean; found: number; reason?: string | null };
export type Contacts = { contacts: Contact[]; discovered: Contact[]; application?: string; detection?: ContactDetection };
export type ContactResult = {
  contact: Contact | null;
  application: string;
  saved: boolean;
  applied: boolean;
  pending: boolean;
  restart_required: boolean;
  message?: string;
};
export type ContactChange = {
  op: 'register' | 'update' | 'remove';
  peerId: string;
  kind: 'private' | 'group';
  name?: string;
  enabled?: boolean;
};

async function request<T>(accountId: string | null, signal?: AbortSignal, change?: ContactChange, detect = false): Promise<T> {
  const params = new URLSearchParams();
  if (accountId && !change) params.set('accountId', accountId);
  if (detect && !change) params.set('detect', '1');
  const query = params.toString() ? '?' + params.toString() : '';
  let response: Response;
  let result: Record<string, unknown> | null;
  try {
    response = await fetch('/api/console/contacts' + query, {
      method: change ? 'POST' : 'GET',
      cache: 'no-store',
      credentials: 'omit',
      signal: signal || AbortSignal.timeout(60000),
      headers: {
        'X-Console-Read': '1',
        ...(change ? { 'X-Console-Write': '1', 'Content-Type': 'application/json' } : {}),
      },
      ...(change ? { body: JSON.stringify({ ...change, ...(accountId ? { accountId } : {}) }) } : {}),
    });
    result = await parseJsonSafe<Record<string, unknown>>(response);
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error;
    if (error instanceof DOMException && error.name === 'TimeoutError') {
      throw new Error('请求超时，请稍后重试。');
    }
    throw new Error('无法连接联系人接口，请确认启动器正在运行。');
  }
  if (!response.ok) {
    throw new Error(resolveErrorMessage(result, lookupNativeError, '联系人操作失败，请稍后重试。'));
  }
  if (!result) {
    throw new Error('联系人接口返回了异常内容，请刷新重试。');
  }
  return result as T;
}

export const readContacts = (accountId: string | null, signal: AbortSignal) => request<Contacts>(accountId, signal);
export const detectContacts = (accountId: string | null, signal?: AbortSignal) => request<Contacts>(accountId, signal, undefined, true);
export const writeContact = (accountId: string | null, change: ContactChange) => request<ContactResult>(accountId, undefined, change);
