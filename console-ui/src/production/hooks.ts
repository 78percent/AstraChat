import { useCallback, useEffect, useRef, useState, type SetStateAction } from 'react';
import { useAccountApi } from '../api/account-scope';
import { clearLiveCache, type LiveBootstrap } from '../api/live-data';
import { RequestScope } from './model';

export function useResource<T>(load:(signal:AbortSignal)=>Promise<T>, poll=0) {
  const [data,storeData]=useState<T|null>(null),[error,setError]=useState(''),[loading,setLoading]=useState(true);
  const scope=useRef(new RequestScope()), controller=useRef<AbortController|null>(null);
  const refresh=useCallback(async()=>{
    controller.current?.abort(); const abort=new AbortController(); controller.current=abort;
    const ticket=scope.current.begin(); setLoading(true);
    try {const value=await load(abort.signal);if(!abort.signal.aborted && scope.current.current(ticket)){storeData(value);setError('');}}
    catch(e){if(!abort.signal.aborted && scope.current.current(ticket))setError(e instanceof Error?e.message:'读取失败');}
    finally{if(scope.current.current(ticket)&&!abort.signal.aborted)setLoading(false);}
  },[load]);
  useEffect(()=>{
    storeData(null); setError(''); void refresh();
    const timer=poll?window.setInterval(()=>void refresh(),poll):undefined;
    return ()=>{scope.current.invalidate();controller.current?.abort();window.clearInterval(timer);};
  },[refresh,poll]);
  const setData=useCallback((value:SetStateAction<T|null>)=>{scope.current.invalidate();controller.current?.abort();storeData(value);setLoading(false);},[]);
  return {data,error,loading,refresh,setData};
}
export function useBootstrap(){
  const {readLive}=useAccountApi();
  const load=useCallback((signal:AbortSignal)=>readLive<LiveBootstrap>('bootstrap',signal),[readLive]);
  const resource=useResource(load);
  const refresh=useCallback(()=>{clearLiveCache();return resource.refresh();},[resource.refresh]);
  useEffect(()=>{const reload=()=>void refresh();window.addEventListener('console-replica-ready',reload);window.addEventListener('console-replica-replaced',reload);return()=>{window.removeEventListener('console-replica-ready',reload);window.removeEventListener('console-replica-replaced',reload);};},[refresh]);
  return {...resource,refresh};
}
// Use at asynchronous write boundaries as well as reads: account/contact views unmount on scope changes.
export function useAlive(){const ref=useRef(true);useEffect(()=>{ref.current=true;return()=>{ref.current=false;};},[]);return ref;}
