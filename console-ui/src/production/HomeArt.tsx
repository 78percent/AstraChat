import { useEffect, useRef, useState } from 'react';
import { assetUrl } from '../api/http';

const greetings = [
  { before: 5, lines: ['又熬夜了？', '还没睡呀', '这么晚还在呀'] },
  { before: 11, lines: ['早呀，睡得怎么样？', '新的一天，早上好', '早呀，吃过早餐了吗？'] },
  { before: 14, lines: ['中午好', '吃过午饭了吗？', '午间好，歇一会儿？'] },
  { before: 18, lines: ['下午好', '下午好，喝杯茶吗？', '下午好，要歇一会儿吗？'] },
  { before: 22, lines: ['晚上好，今天辛苦了', '吃过晚饭了吗？', '晚上好，歇下来了没？'] },
  { before: 24, lines: ['又熬夜了？', '夜深了，早点休息', '还没休息呀'] },
];
const greetingKey = 'astrachat:last-home-greeting';
const portraitKey = 'astrachat:home-portrait';
const defaultPortrait = assetUrl('visual/home-images/plana-welcome.webp');
const pick = (items: string[]) => items[Math.floor(Math.random() * items.length)];
const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

export function useHomeGreeting() {
  const [greeting] = useState(() => {
    let previous = '';
    try { previous = sessionStorage.getItem(greetingKey) || ''; } catch { /* Optional UI preference. */ }
    const pool = greetings.find(group => new Date().getHours() < group.before)!.lines;
    return pick(pool.filter(text => text !== previous));
  });
  useEffect(() => { try { sessionStorage.setItem(greetingKey, greeting); } catch { /* Still usable without storage. */ } }, [greeting]);
  return greeting;
}

export function HomePortrait() {
  const [files, setFiles] = useState([defaultPortrait]);
  const [current, setCurrent] = useState(defaultPortrait);
  const [incoming, setIncoming] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const oldImage = useRef<HTMLImageElement>(null);
  const nextImage = useRef<HTMLImageElement>(null);
  const mounted = useRef(false);
  const changing = useRef(false);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    void fetch(assetUrl('visual/home-images/manifest.json'), { signal: controller.signal, credentials: 'omit', cache: 'no-store' })
      .then(response => response.ok ? response.json() as Promise<unknown> : [])
      .then(manifest => {
        if (!mounted.current || !Array.isArray(manifest)) return;
        const sources = [...new Set(manifest.filter((item): item is string => typeof item === 'string' && /^home-images\/[\w.-]+\.(png|webp|avif)$/i.test(item)).map(item => assetUrl('visual/' + item)))];
        if (!sources.length) return;
        let saved = '';
        try { saved = sessionStorage.getItem(portraitKey) || ''; } catch { /* Optional UI preference. */ }
        setFiles(sources);
        setCurrent(sources.includes(saved) ? saved : pick(sources));
        sources.forEach(src => { const preload = new Image(); preload.src = src; });
      }).catch(() => { /* Keep the bundled portrait when its manifest is unavailable. */ });
    return () => { mounted.current = false; controller.abort(); };
  }, []);

  useEffect(() => {
    if (!incoming) return;
    let cancelled = false;
    const animations: Animation[] = [];
    if (!reducedMotion() && oldImage.current && nextImage.current) {
      animations.push(nextImage.current.animate([{ opacity: 0, transform: 'translateY(6px) scale(.985)' }, { opacity: 1, transform: 'translateY(0) scale(1)' }], { duration: 540, easing: 'cubic-bezier(.22,1,.36,1)', fill: 'forwards' }));
      animations.push(oldImage.current.animate([{ opacity: 1, transform: 'translateY(0) scale(1)' }, { opacity: 0, transform: 'translateY(-4px) scale(1.015)' }], { duration: 380, easing: 'ease-out', fill: 'forwards' }));
    }
    void Promise.all(animations.map(animation => animation.finished)).then(() => {
      if (cancelled) return;
      setCurrent(incoming);
      setIncoming(null);
      setBusy(false);
      changing.current = false;
      try { sessionStorage.setItem(portraitKey, incoming); } catch { /* Optional UI preference. */ }
    }).catch(() => {});
    return () => { cancelled = true; animations.forEach(animation => animation.cancel()); };
  }, [incoming]);

  const change = async () => {
    if (changing.current) return;
    const press = reducedMotion() ? null : button.current?.animate([{ transform: 'scale(1)' }, { transform: 'scale(.955)', offset: .4 }, { transform: 'scale(1)' }], { duration: 260, easing: 'cubic-bezier(.2,.8,.2,1)' });
    const choices = files.filter(src => src !== current);
    if (!choices.length) return;
    changing.current = true;
    setBusy(true);
    const next = pick(choices);
    const preload = new Image();
    preload.src = next;
    try {
      await Promise.all([preload.decode(), press?.finished]);
      if (mounted.current) setIncoming(next);
    } catch {
      changing.current = false;
      if (mounted.current) setBusy(false);
    }
  };
  return <button ref={button} className="portrait-button" type="button" aria-label="切换首页图片" aria-busy={busy} onClick={() => void change()}><img ref={oldImage} className="portrait-image" src={current} alt="首页角色" />{incoming && <img ref={nextImage} className="portrait-image" src={incoming} alt="" aria-hidden="true" />}</button>;
}
