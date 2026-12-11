import { App } from 'antd';
import { useCallback, useEffect, useId, useRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { Icon } from './icons';
export { Icon };
export function Button({children,icon,className='',...props}:ButtonHTMLAttributes<HTMLButtonElement>&{icon?:string}){return <button type="button" className={'button '+className} {...props}>{icon&&<Icon name={icon}/>} {children}</button>;}
export function Switch({label,checked,disabled,onChange,className='switch'}:{label:string;checked:boolean;disabled?:boolean;onChange:(value:boolean)=>void;className?:string}){return <button type="button" role="switch" aria-label={label} aria-checked={checked} disabled={disabled} className={className} onClick={()=>onChange(!checked)}><span/></button>;}
export function Notice({error,children,retry}:{error?:string;children?:ReactNode;retry?:()=>void}){if(!error&&!children)return null;return <div className={'production-notice '+(error?'is-error':'')} role={error?'alert':'status'}>{error}{children}{retry&&<Button onClick={retry}>重试</Button>}</div>;}
export function useFeedback() {
 const { message } = App.useApp();
 const key = useId();
 return useCallback((text: string) => {
  if (!text) { message.destroy(key); return; }
  const warning = /失败|未保存|尚未|未确认|不一致|重启|离线|本机|暂不可用|连接后|正在|未开启/.test(text);
  void message.open({key, type: warning ? 'warning' : 'success', content: text, duration: warning ? 5 : 3});
 }, [key, message]);
}
export function Empty({children='暂无数据'}:{children?:ReactNode}){return <div className="cx-empty">{children}</div>;}
export function Field({label,children}:{label:string;children:ReactNode}){return <label className="field"><span>{label}</span>{children}</label>;}
export function Dialog({title,children,onClose,onSubmit,submit='保存',busy=false,className='',bodyClassName='',footer}:{title:string;children:ReactNode;onClose:()=>void;onSubmit?:()=>void|Promise<void>;submit?:string;busy?:boolean;className?:string;bodyClassName?:string;footer?:ReactNode}){
 const ref=useRef<HTMLDialogElement>(null),id=useId();
 useEffect(()=>{const focus=document.activeElement as HTMLElement|null;ref.current?.showModal();return()=>{ref.current?.close();focus?.isConnected&&focus.focus();};},[]);
 return <dialog ref={ref} className={'production-dialog cx-dialog '+className} aria-labelledby={id} onCancel={e=>{e.preventDefault();if(!busy)onClose();}} onClick={e=>{if(e.target===e.currentTarget&&!busy)onClose();}}><form onSubmit={e=>{e.preventDefault();if(!busy)void onSubmit?.();}}><div className="dialog-heading"><h2 id={id}>{title}</h2><button type="button" className="icon-button" disabled={busy} aria-label="关闭" onClick={onClose}><Icon name="close"/></button></div><fieldset className={'production-dialog-body '+bodyClassName} disabled={busy}>{children}</fieldset><div className="dialog-actions">{footer !== undefined ? footer : <><Button disabled={busy} onClick={onClose}>{onSubmit?'取消':'关闭'}</Button>{onSubmit&&<Button type="submit" className="primary" disabled={busy}>{busy?'正在保存…':submit}</Button>}</>}</div></form></dialog>;
}
export function Pending({label}:{label:string}){return <div className="rs-row"><span>{label}</span><div className="rs-control"><span className="rs-pending">待接入</span><Switch label={label} checked={false} disabled onChange={()=>{}}/></div></div>;}
