import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ButtonHTMLAttributes,
  type ReactNode,
} from 'react';
import { Icon } from './icons';
import type { FeedbackTone } from './model';

export { Icon };

type ToastItem = {
  key: string;
  text: string;
  tone: FeedbackTone;
};

type ToastController = {
  show: (key: string, text: string, tone?: FeedbackTone) => void;
  dismiss: (key: string) => void;
};

const ToastContext = createContext<ToastController | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const timers = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  const dismiss = useCallback((key: string) => {
    const existing = timers.current.get(key);
    if (existing) {
      clearTimeout(existing);
      timers.current.delete(key);
    }
    setToasts(items => items.filter(item => item.key !== key));
  }, []);

  const show = useCallback((key: string, text: string, tone: FeedbackTone = 'success') => {
    if (!text) {
      dismiss(key);
      return;
    }
    const existing = timers.current.get(key);
    if (existing) clearTimeout(existing);
    setToasts(items => {
      const next = [...items.filter(item => item.key !== key), { key, text, tone }];
      return next.slice(-3);
    });
    const duration = tone === 'success' ? 3000 : 5000;
    timers.current.set(key, setTimeout(() => { dismiss(key); }, duration));
  }, [dismiss]);

  useEffect(() => () => {
    timers.current.forEach(timer => clearTimeout(timer));
    timers.current.clear();
  }, []);

  const value = useMemo(() => ({ show, dismiss }), [show, dismiss]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      {toasts.length > 0 && (
        <div className="toast-viewport" aria-live="polite" aria-relevant="additions text">
          {toasts.map(item => (
            <div
              key={item.key}
              className={'toast-item is-' + item.tone}
              role={item.tone === 'error' ? 'alert' : 'status'}
            >
              <span>{item.text}</span>
              <button
                type="button"
                className="toast-dismiss"
                aria-label="关闭提示"
                onClick={() => dismiss(item.key)}
              >
                <Icon name="close" />
              </button>
            </div>
          ))}
        </div>
      )}
    </ToastContext.Provider>
  );
}

export function Button({
  children,
  icon,
  className = '',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { icon?: string }) {
  return (
    <button type="button" className={'button ' + className} {...props}>
      {icon && <Icon name={icon} />} {children}
    </button>
  );
}

export function Switch({
  label,
  checked,
  disabled,
  onChange,
  className = 'switch',
}: {
  label: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (value: boolean) => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-label={label}
      aria-checked={checked}
      disabled={disabled}
      className={className}
      onClick={() => onChange(!checked)}
    >
      <span />
    </button>
  );
}

export function Notice({
  error,
  children,
  retry,
}: {
  error?: string;
  children?: ReactNode;
  retry?: () => void;
}) {
  if (!error && !children) return null;
  return (
    <div className={'production-notice ' + (error ? 'is-error' : '')} role={error ? 'alert' : 'status'}>
      {error}
      {children}
      {retry && <Button onClick={retry}>重试</Button>}
    </div>
  );
}

export function useFeedback() {
  const controller = useContext(ToastContext);
  const key = useId();
  return useCallback(
    (text: string, tone: FeedbackTone = 'success') => {
      if (!controller) return;
      if (!text) {
        controller.dismiss(key);
        return;
      }
      controller.show(key, text, tone);
    },
    [controller, key],
  );
}

export function DropdownMenu({
  label,
  title,
  className = '',
  disabled = false,
  children,
}: {
  label: string;
  title?: string;
  className?: string;
  disabled?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDetailsElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (disabled) setOpen(false);
  }, [disabled]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (event.target instanceof Node && !ref.current?.contains(event.target)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  return (
    <details
      ref={ref}
      className={('quiet-menu ' + className).trim()}
      open={open}
      onToggle={event => setOpen(!disabled && event.currentTarget.open)}
      onBlur={event => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setOpen(false);
        }
      }}
      onKeyDown={event => {
        if (event.key === 'Escape' && open) {
          event.preventDefault();
          event.stopPropagation();
          setOpen(false);
          ref.current?.querySelector('summary')?.focus();
        }
      }}
    >
      <summary
        aria-label={label}
        title={title ?? label}
        aria-expanded={open}
        aria-disabled={disabled}
        onClick={event => {
          if (disabled) event.preventDefault();
        }}
      >
        <Icon name="more" />
      </summary>
      <div
        className="quiet-menu-items"
        onClick={event => {
          if ((event.target as HTMLElement).closest('button:not(:disabled)')) {
            setOpen(false);
            ref.current?.querySelector('summary')?.focus();
          }
        }}
      >
        {children}
      </div>
    </details>
  );
}

export function Empty({ children = '暂无数据' }: { children?: ReactNode }) {
  return <div className="cx-empty">{children}</div>;
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}

export function Dialog({
  title,
  children,
  onClose,
  onSubmit,
  submit = '保存',
  busy = false,
  className = '',
  bodyClassName = '',
  footer,
}: {
  title: string;
  children: ReactNode;
  onClose: () => void;
  onSubmit?: () => void | Promise<void>;
  submit?: string;
  busy?: boolean;
  className?: string;
  bodyClassName?: string;
  footer?: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const focus = document.activeElement as HTMLElement | null;
    ref.current?.showModal();
    return () => {
      ref.current?.close();
      if (focus?.isConnected) focus.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className={'production-dialog cx-dialog ' + className}
      aria-labelledby={id}
      onCancel={e => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      onClick={e => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <form
        onSubmit={e => {
          e.preventDefault();
          if (!busy) void onSubmit?.();
        }}
      >
        <div className="dialog-heading">
          <h2 id={id}>{title}</h2>
          <button type="button" className="icon-button" disabled={busy} aria-label="关闭" onClick={onClose}>
            <Icon name="close" />
          </button>
        </div>
        <fieldset className={'production-dialog-body ' + bodyClassName} disabled={busy}>
          {children}
        </fieldset>
        <div className="dialog-actions">
          {footer !== undefined ? (
            footer
          ) : (
            <>
              <Button disabled={busy} onClick={onClose}>
                {onSubmit ? '取消' : '关闭'}
              </Button>
              {onSubmit && (
                <Button type="submit" className="primary" disabled={busy}>
                  {busy ? '正在保存…' : submit}
                </Button>
              )}
            </>
          )}
        </div>
      </form>
    </dialog>
  );
}

export function Pending({ label }: { label: string }) {
  return (
    <div className="rs-row">
      <span>{label}</span>
      <div className="rs-control">
        <span className="rs-pending">待接入</span>
        <Switch label={label} checked={false} disabled onChange={() => {}} />
      </div>
    </div>
  );
}
