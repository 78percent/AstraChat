import { Component, lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { AccountScope } from '../api/account-scope';
import { nativeRequest, type AccountsState, type LegacyPreview } from '../api/accounts';
import { assetUrl } from '../api/http';
import { THEME_KEY, readTheme, type Theme } from '../preferences';
import { OfflineStatus } from '../offline-status';
import { useBootstrap, useResource } from './hooks';
import { resolveRoute, routeHash, type Page } from './model';
import { AccountManager, AccountMenu } from './Accounts';
import { useAccountProfile } from './useAccountProfile';
import { ProductionHome, RuntimeConfirmation, RuntimePage, useRuntime } from './runtime';
import { Button, Empty, Icon, Notice, ToastProvider } from './ui';

const ContextWorkspace = lazy(() =>
  import('./ContextWorkspace').then(mod => ({ default: mod.ContextWorkspace })),
);
const Personas = lazy(() =>
  import('./Personas').then(mod => ({ default: mod.Personas })),
);
const Schedules = lazy(() =>
  import('./Schedules').then(mod => ({ default: mod.Schedules })),
);
const Settings = lazy(() =>
  import('./Settings').then(mod => ({ default: mod.Settings })),
);

const navigation: [Page, string][] = [
  ['home', '首页'],
  ['context', '上下文管理'],
  ['personas', '角色卡管理'],
  ['schedules', '定时任务'],
  ['settings', '自定义配置'],
];
const contextPages: Page[] = ['context', 'memory', 'worldbook'];

class RouteErrorBoundary extends Component<
  { resetKey: string; children: ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidUpdate(prevProps: { resetKey: string }) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }

  componentDidCatch(error: unknown) {
    console.error('[AstraChat] Route module failed to load:', error);
  }

  render() {
    if (this.state.hasError) {
      return (
        <Notice
          error="页面模块加载失败，请确认启动器运行后刷新页面。"
          retry={() => window.location.reload()}
        />
      );
    }
    return this.props.children;
  }
}

export function ProductionApp() {
  const [route, setRoute] = useState(() => resolveRoute(window.location.hash));
  const [preference, setPreference] = useState<Theme>(() => {
    try {
      return readTheme(localStorage);
    } catch {
      return 'light';
    }
  });
  const [systemDark, setSystemDark] = useState(
    () => window.matchMedia('(prefers-color-scheme: dark)').matches,
  );
  const [preferenceError, setPreferenceError] = useState('');
  const dark = preference === 'dark' || (preference === 'system' && systemDark);

  useEffect(() => {
    const handler = () => setRoute(resolveRoute(window.location.hash));
    window.addEventListener('hashchange', handler);
    return () => window.removeEventListener('hashchange', handler);
  }, []);

  useEffect(() => {
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const update = () => setSystemDark(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);

  useEffect(() => {
    document.body.dataset.theme = dark ? 'dark' : 'light';
    document.documentElement.style.colorScheme = dark ? 'dark' : 'light';
  }, [dark]);

  const setTheme = (value: Theme) => {
    setPreference(value);
    try {
      localStorage.setItem(THEME_KEY, value);
      setPreferenceError('');
    } catch {
      setPreferenceError('主题仅对本次打开生效');
    }
  };

  const loadAccounts = useCallback(
    (signal: AbortSignal) => nativeRequest<AccountsState>('accounts', undefined, signal),
    [],
  );
  const accounts = useResource(loadAccounts, 4000);
  const loadLegacy = useCallback(
    (signal: AbortSignal) => nativeRequest<LegacyPreview>('legacy-preview', undefined, signal),
    [],
  );
  const legacy = useResource(loadLegacy);
  const navigate = (page: Page, accountId = route.accountId) => {
    window.location.hash = routeHash(page, accountId);
  };

  return (
    <ToastProvider>
      <AccountScope.Provider value={route.accountId}>
        <ScopedShell
          key={route.accountId || 'legacy'}
          route={route}
          accounts={accounts.data}
          legacy={legacy.data}
          accountError={accounts.error}
          refreshAccounts={accounts.refresh}
          navigate={navigate}
          preference={preference}
          setTheme={setTheme}
          dark={dark}
          preferenceError={preferenceError}
        />
      </AccountScope.Provider>
    </ToastProvider>
  );
}

type ShellProps = {
  route: ReturnType<typeof resolveRoute>;
  accounts: AccountsState | null;
  legacy: LegacyPreview | null;
  accountError: string;
  refreshAccounts: () => Promise<void>;
  navigate: (page: Page, accountId?: string | null) => void;
  preference: Theme;
  setTheme: (value: Theme) => void;
  dark: boolean;
  preferenceError: string;
};

function ScopedShell({
  route,
  accounts,
  legacy,
  accountError,
  refreshAccounts,
  navigate,
  preference,
  setTheme,
  dark,
  preferenceError,
}: ShellProps) {
  const [collapsed, setCollapsed] = useState(() => {
    try {
      return localStorage.getItem('astrchat-sidebar-collapsed') === 'true';
    } catch {
      return false;
    }
  });
  const [settingsTab, setSettingsTab] = useState('model');
  const [scheduleTab, setScheduleTab] = useState('tasks');
  const [manageContactsRequest, setManageContactsRequest] = useState(0);

  const bootstrap = useBootstrap();
  const runtime = useRuntime(accounts?.runtime || null, refreshAccounts, accountError);
  const page = route.page;
  const active = contextPages.includes(page) ? 'context' : page === 'runtime' ? 'settings' : page;
  const selectAccount = (id: string | null) => navigate(page, id);
  const accountProps = {
    data: accounts,
    legacy,
    accountId: route.accountId,
    select: selectAccount,
    refresh: refreshAccounts,
    error: accountError,
  };
  const account = accounts?.accounts.find(a => a.id === route.accountId);
  const {
    profile,
    error: profileError,
    refresh: refreshProfile,
  } = useAccountProfile(route.accountId ? account?.self_id : legacy?.selfId);

  // The user requested real display identity; read the selected account once, never poll or register it.
  useEffect(() => {
    void refreshProfile();
  }, [refreshProfile]);

  const isMissingAccount = !!route.accountId && !!accounts && !account;

  useEffect(() => {
    document.title =
      'AstraChat' +
      (page === 'home' ? '' : ' · ' + (navigation.find(([id]) => id === active)?.[1] || '微信账号'));
  }, [page, active]);

  const collapse = () =>
    setCollapsed(value => {
      try {
        localStorage.setItem('astrchat-sidebar-collapsed', String(!value));
      } catch {
        // Optional UI preference.
      }
      return !value;
    });

  const tabs =
    page === 'settings'
      ? [
          ['model', '模型配置', 'model'],
          ['abilities', '功能', 'abilities'],
          ['data', '数据', 'data'],
          ['appearance', '外观', 'appearance'],
        ]
      : [
          ['tasks', '定时任务', 'schedules'],
          ['runs', '执行记录', 'history'],
          ['deleted', '已删除', 'deleted'],
        ];

  const clearManageContactsRequest = useCallback(() => setManageContactsRequest(0), []);

  return (
    <div className={'shell ' + (collapsed ? 'sidebar-collapsed' : '')}>
      <a
        className="production-skip"
        href="#content"
        onClick={e => {
          e.preventDefault();
          document.getElementById('content')?.focus();
        }}
      >
        跳到主要内容
      </a>
      <aside className="sidebar" id="sidebar">
        <div className="sidebar-heading">
          <a
            className="brand"
            href={routeHash('home', route.accountId)}
            aria-label="AstraChat 控制中心首页"
          >
            <img
              className="brand-character"
              src={assetUrl('visual/ui-art/brand-plana-stretch.webp')}
              alt=""
              width="48"
              height="60"
            />
            <span className="brand-copy">
              <span className="brand-name">AstraChat</span>
              <span className="brand-caption">控制中心</span>
            </span>
          </a>
          <button
            className="sidebar-toggle"
            type="button"
            aria-label={collapsed ? '展开侧边栏' : '收起侧边栏'}
            aria-controls="sidebar"
            aria-expanded={!collapsed}
            onClick={collapse}
          >
            <Icon name="collapse" />
          </button>
        </div>
        <nav id="navigation" aria-label="主要导航">
          {navigation.map(([id, label]) => (
            <a
              key={id}
              href={routeHash(id, route.accountId)}
              className={'nav-item ' + (active === id ? 'active' : '')}
              aria-current={active === id ? 'page' : undefined}
              title={label}
            >
              <Icon name={id} variant="navigation" />
              <span>{label}</span>
            </a>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <AccountMenu
            {...accountProps}
            error={accountError || profileError}
            refreshProfile={refreshProfile}
            profile={profile}
            state={runtime}
            manage={() => navigate('accounts')}
            manageContacts={() => {
              setManageContactsRequest(value => value + 1);
              navigate('context');
            }}
          />
          <button
            type="button"
            className="theme-toggle"
            aria-label={dark ? '切换到浅色主题' : '切换到深色主题'}
            onClick={() => setTheme(dark ? 'light' : 'dark')}
          >
            <Icon name={dark ? 'moon' : 'sun'} />
          </button>
        </div>
      </aside>
      <div className="workspace" data-view={page}>
        <header className={'topbar ' + (page === 'home' ? 'home-bar' : '')} id="page-bar">
          <div className="page-bar-navigation">
            {contextPages.includes(page) ? (
              <nav className="refined-route-tabs" aria-label="上下文与记忆">
                {(
                  [
                    ['context', '上下文管理'],
                    ['memory', '长期记忆'],
                    ['worldbook', '世界书'],
                  ] as [Page, string][]
                ).map(([id, label]) => (
                  <a
                    key={id}
                    href={routeHash(
                      id,
                      route.accountId,
                      route.peerId && (route.kind === 'group' || route.kind === 'private')
                        ? { peerId: route.peerId, kind: route.kind }
                        : null,
                    )}
                    aria-current={page === id ? 'page' : undefined}
                  >
                    <Icon name={id} variant="navigation" />
                    <span>{label}</span>
                  </a>
                ))}
              </nav>
            ) : page === 'settings' || page === 'schedules' ? (
              <nav
                className="refined-route-tabs"
                aria-label={page === 'settings' ? '自定义配置' : '定时任务'}
              >
                {tabs.map(([id, label, icon]) => (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={(page === 'settings' ? settingsTab : scheduleTab) === id}
                    onClick={() =>
                      page === 'settings' ? setSettingsTab(id) : setScheduleTab(id)
                    }
                  >
                    <Icon name={icon} />
                    <span>{label}</span>
                  </button>
                ))}
              </nav>
            ) : page !== 'home' ? (
              <nav className="refined-route-tabs">
                <a href={routeHash(page, route.accountId)} aria-current="page">
                  <Icon name={page} variant="navigation" />
                  <span>
                    {page === 'personas'
                      ? '角色卡管理'
                      : page === 'accounts'
                        ? '微信账号'
                        : '运行状态'}
                  </span>
                </a>
              </nav>
            ) : null}
          </div>
          <div className="page-bar-actions" id="page-bar-actions" />
          {page === 'runtime' && (
            <Button onClick={() => navigate('settings')}>返回配置</Button>
          )}
        </header>
        <div className="production-status">
          <Notice>{preferenceError}</Notice>
          <OfflineStatus />
        </div>
        <main id="content" tabIndex={-1} aria-label={page}>
          <div className={page === 'home' ? 'home-page' : 'page'}>
            {isMissingAccount ? (
              <Notice error="所选账号不存在；原有微信数据未受影响。">
                <Button onClick={() => selectAccount(null)}>使用原有配置</Button>
              </Notice>
            ) : page === 'home' ? (
              <ProductionHome state={runtime} name={profile?.displayName} />
            ) : page === 'accounts' ? (
              <AccountManager {...accountProps} />
            ) : page === 'runtime' ? (
              <RuntimePage state={runtime} />
            ) : (
              <RouteErrorBoundary key={`${active}:${route.accountId || 'legacy'}`} resetKey={page}>
                <Suspense fallback={<Empty>页面加载中…</Empty>}>
                  {contextPages.includes(page) ? (
                    <>
                      <Notice error={bootstrap.error} retry={() => void bootstrap.refresh()} />
                      <ContextWorkspace
                        manageContactsRequest={manageContactsRequest}
                        onManageContactsHandled={clearManageContactsRequest}
                        page={page}
                        data={bootstrap.data}
                        peerId={route.peerId}
                        kind={route.kind}
                        refresh={() => void bootstrap.refresh()}
                      />
                    </>
                  ) : page === 'schedules' ? (
                    <Schedules tab={scheduleTab} />
                  ) : page === 'settings' ? (
                    <>
                      <Notice error={bootstrap.error} retry={() => void bootstrap.refresh()} />
                      <Settings
                        tab={settingsTab}
                        data={bootstrap.data}
                        refresh={bootstrap.refresh}
                        theme={preference}
                        setTheme={setTheme}
                        navigate={navigate}
                      />
                    </>
                  ) : bootstrap.data ? (
                    <Personas data={bootstrap.data} refresh={bootstrap.refresh} />
                  ) : (
                    <>
                      <Notice error={bootstrap.error} retry={() => void bootstrap.refresh()} />
                      {!bootstrap.error && <Empty>读取角色库…</Empty>}
                    </>
                  )}
                </Suspense>
              </RouteErrorBoundary>
            )}
          </div>
        </main>
      </div>
      <RuntimeConfirmation state={runtime} />
    </div>
  );
}
