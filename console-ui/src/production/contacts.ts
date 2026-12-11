import { nativeErrorMessage } from '../api/accounts';
import type { Contact } from './model';
export type Contacts = { contacts: Contact[]; discovered: Contact[]; application?: string };
export type ContactResult = { contact: Contact | null; application: string; saved: boolean; applied: boolean; pending: boolean; restart_required: boolean; message?: string };
export type ContactChange = { op:'register'|'update'|'remove'; peerId:string; kind:'private'|'group'; name?:string; enabled?:boolean };
async function request<T>(accountId:string|null, signal?:AbortSignal, change?:ContactChange):Promise<T> {
  const query=accountId && !change ? '?'+new URLSearchParams({accountId}) : '';
  const response=await fetch('/api/console/contacts'+query,{method:change?'POST':'GET',cache:'no-store',credentials:'omit',signal:signal || AbortSignal.timeout(60000),headers:{'X-Console-Read':'1',...(change?{'X-Console-Write':'1','Content-Type':'application/json'}:{})},...(change?{body:JSON.stringify({...change,...(accountId?{accountId}:{})})}:{})});
  const result=await response.json();
  if(!response.ok)throw Error(result.message || nativeErrorMessage(result.reason || result.error || '联系人操作失败'));
  return result;
}
export const readContacts=(accountId:string|null,signal:AbortSignal)=>request<Contacts>(accountId,signal);
export const writeContact=(accountId:string|null,change:ContactChange)=>request<ContactResult>(accountId,undefined,change);
