import { useAccountApi } from "./api/account-scope";
import { useEffect, useRef, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Modal,
  Select,
  Spin,
  Typography,
} from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import {
  clearLiveCache,
  mergeOlder,
  sessionKey,
  type LiveBootstrap,
  type LiveDetail,
  type LiveSession,
} from "./api/live-data";
import { RealSettings } from "./pages/settings/SettingsPage";
import { RealPersonas } from "./pages/personas/PersonasPage";
import { RealWorldbook } from "./pages/worldbook/WorldbookPage";
import { RealSchedules } from "./pages/schedules/SchedulesPage";
import { memoryAction } from "./pages/context/conversation";
import { date } from "./pages/context/format";
import { ContextPanel } from "./pages/context/ContextPanel";
import { AccountConfiguration } from "./pages/accounts/AccountConfiguration";
import { ContextDemo } from "./pages/context/ContextDemo";
import { SummaryEditor, SessionSummary } from "./pages/context/SummaryEditor";

const { Paragraph } = Typography;

const sessionLabel = (s: LiveSession) =>
  `${s.channelLabel} · ${s.kind === "group" ? "群聊" : "私聊"} ${s.peerLabel}`;

export function LiveConsole({
  route,
  active = true,
}: {
  route: string;
  active?: boolean;
}) {
  const { accountId } = useAccountApi();
  const pageRoute = route.split("?")[0];
  const query = new URLSearchParams(route.split("?")[1] || "");
  return !accountId && new URLSearchParams(window.location.search).get("preview") ===
    "context" && pageRoute === "/context" ? <ContextDemo /> : <div className="page-stack">
      {accountId && pageRoute === "/model-settings" && <AccountConfiguration accountId={accountId} saved={() => window.dispatchEvent(new Event("console-replica-replaced"))} />}
      <LiveRuntime route={pageRoute} active={active} targetKind={query.get("kind")} targetPeer={query.get("peerId")} />
    </div>;
}

function LiveRuntime({
  route,
  active = true,
  targetKind,
  targetPeer,
}: {
  route: string;
  active?: boolean;
  targetKind: string | null;
  targetPeer: string | null;
}) {
  const { accountId, readLive, writeControl } = useAccountApi();
  const { message, modal } = App.useApp();
  const [bootstrap, setBootstrap] = useState<LiveBootstrap | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [selected, setSelected] = useState(() => {
    try {
      return localStorage.getItem(`astrchat-session:${accountId || "legacy"}`) || (!accountId ? localStorage.getItem("astrchat-session") : "") || "";
    } catch {
      return "";
    }
  });
  const [visited, setVisited] = useState<string[]>([route]);
  useEffect(() => {
    setVisited((old) => (old.includes(route) ? old : [...old, route]));
  }, [route]);
  useEffect(() => {
    if (!targetPeer || !bootstrap) return;
    const target = bootstrap.sessions.find(session => session.kind === targetKind && session.peerId === targetPeer && session.activePersona)
      || bootstrap.sessions.find(session => session.kind === targetKind && session.peerId === targetPeer);
    setSelected(target?.id || "");
  }, [targetKind, targetPeer, bootstrap]);
  useEffect(() => {
    if (selected) {
      try {
        localStorage.setItem(`astrchat-session:${accountId || "legacy"}`, selected);
      } catch {}
    }
  }, [selected, accountId]);
  const [record, setRecord] = useState<{
    key: string;
    detail: LiveDetail;
  } | null>(null);
  const [detailError, setDetailError] = useState("");
  const [restoreOpen, setRestoreOpen] = useState(false);
  const [backupId, setBackupId] = useState<string>();
  const [loadingOlder, setLoadingOlder] = useState(false);
  const requestRef = useRef<AbortController | null>(null);
  const lastPersona = useRef("");
  const selection = bootstrap?.sessions.find((s) => s.id === selected);
  const key = selection ? `${refresh}:${sessionKey(selection)}` : "";
  const currentKey = useRef(key);
  currentKey.current = key;
  const detail = record?.key === key ? record.detail : null;
  const loading = Boolean(selection && !detail && !detailError);

  useEffect(() => {
    const controller = new AbortController();
    setError("");
    setDetailError("");
    readLive<LiveBootstrap>("bootstrap", controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        if (data.schemaVersion !== 1) throw new Error("数据接口版本不匹配。");
        setBootstrap(data);
        const changedPersona =
          !!lastPersona.current && lastPersona.current !== data.persona.id;
        lastPersona.current = data.persona.id;
        setSelected((prior) =>
          !changedPersona && data.sessions.some((s) => s.id === prior)
            ? prior
            : data.sessions.find((s) => s.activePersona)?.id || "",
        );
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e.message);
      });
    return () => controller.abort();
  }, [refresh, readLive]);

  useEffect(() => {
    setRecord(null);
    setDetailError("");
    setLoadingOlder(false);
    setRestoreOpen(false);
    setBackupId(undefined);
    if (!selection) return;
    const controller = new AbortController();
    requestRef.current = controller;
    readLive<LiveDetail>(
      `session?id=${selection.id}&epoch=${selection.epoch}`,
      controller.signal,
    )
      .then((data) => {
        if (!controller.signal.aborted && currentKey.current === key)
          setRecord({ key, detail: data });
      })
      .catch((e) => {
        if (!controller.signal.aborted && currentKey.current === key)
          setDetailError(e.message);
      });
    return () => controller.abort();
  }, [key, readLive]);

  useEffect(() => {
    const ready = () => {
      if (!bootstrap) setRefresh((v) => v + 1);
    };
    const replaced = () => {
      setBootstrap(null);
      setRefresh((v) => v + 1);
    };
    window.addEventListener("console-replica-ready", ready);
    window.addEventListener("console-replica-replaced", replaced);
    return () => {
      window.removeEventListener("console-replica-ready", ready);
      window.removeEventListener("console-replica-replaced", replaced);
    };
  }, [bootstrap]);

  async function older() {
    const controller = requestRef.current;
    if (!detail?.nextBefore || !controller || loadingOlder) return;
    setLoadingOlder(true);
    try {
      const next = await readLive<LiveDetail>(
        `session?id=${detail.session.id}&epoch=${detail.session.epoch}&before=${detail.nextBefore}`,
        controller.signal,
      );
      if (!controller.signal.aborted && currentKey.current === key)
        setRecord((prior) =>
          prior?.key === key
            ? { key, detail: mergeOlder(prior.detail, next) }
            : prior,
        );
    } catch (e) {
      if (!controller.signal.aborted && currentKey.current === key)
        setDetailError((e as Error).message);
    } finally {
      if (!controller.signal.aborted && currentKey.current === key)
        setLoadingOlder(false);
    }
  }
  async function mutate(payload: object) {
    if (!detail) throw new Error("请先选择会话");
    await writeControl(memoryAction(detail, payload));
    message.success("操作已完成");
    setRefresh((value) => value + 1);
  }
  const confirmContext = (
    action: "clear" | "restore",
    backupId?: string,
    backup = true,
  ) =>
    modal.confirm({
      title: action === "clear" ? "清空当前会话？" : "恢复这份上下文备份？",
      content:
        action === "clear" && !backup
          ? "仅作用于当前会话。本次不创建备份。"
          : "仅作用于当前会话。修改前会保留一份恢复备份。",
      okText: "确认",
      cancelText: "取消",
      onOk: async () => {
        try {
          await mutate({
            action,
            backupId,
            ...(action === "clear" ? { backup } : {}),
          });
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        }
      },
    });
  const selector = (
    <Select
      aria-label="选择真实会话"
      className="live-session-select"
      value={selection?.id}
      placeholder="暂无会话"
      options={bootstrap?.sessions.map((s) => ({
        value: s.id,
        label: sessionLabel(s) + (s.activePersona ? "" : " · 历史角色"),
      }))}
      onChange={(id) => {
        setDetailError("");
        setSelected(id);
      }}
    />
  );
  if (!bootstrap)
    return (
      <div className="page-stack">
        {error ? (
          <Alert
            type="error"
            showIcon
            message={error}
            action={
              <Button onClick={() => setRefresh((v) => v + 1)}>重试</Button>
            }
          />
        ) : (
          <Card>
            <div className="live-loading">
              <Spin tip="正在读取真实数据">
                <div className="live-spinner" />
              </Spin>
            </div>
          </Card>
        )}
      </div>
    );
  const { persona, sources } = bootstrap;
  const pageFor = (pageRoute: string) => {
    let page;
    if (pageRoute === "/context")
      page = (
        <ContextPanel
          sessions={bootstrap.sessions}
          selected={selected}
          select={setSelected}
          detail={detail}
          loading={loading}
          personaName={persona.name}
          refresh={() => setRefresh((v) => v + 1)}
          mutate={mutate}
          older={older}
          loadingOlder={loadingOlder}
          clear={(backup) => confirmContext("clear", undefined, backup)}
          restore={() => setRestoreOpen(true)}
        />
      );
    else if (pageRoute === "/memory")
      page = (
        <div className="two-columns">
          <Card title="核心记忆">
            <div className="section-toolbar history-toolbar">{selector}</div>
            {detail ? (
              <SummaryEditor
                key={detail.session.version}
                detail={detail}
                mutate={mutate}
              />
            ) : (
              <SessionSummary detail={detail} loading={loading} />
            )}
          </Card>
          <RealWorldbook key={persona.id} />
        </div>
      );
    else if (pageRoute === "/personas")
      page = (
        <RealPersonas data={bootstrap} saved={() => setRefresh((v) => v + 1)} />
      );
    else if (pageRoute === "/model-settings")
      page = (
        <RealSettings
          key={bootstrap.configVersion}
          data={bootstrap}
          saved={() => setRefresh((v) => v + 1)}
        />
      );
    else if (pageRoute === "/reminders")
      page = <RealSchedules active={active && pageRoute === route} />;
    else
      page = (
        <Card>
          <Empty description="页面不存在" />
        </Card>
      );
    return page;
  };
  return (
    <>
      <div className="live-toolbar">
        <Button
          title={`读取于 ${date(bootstrap.fetchedAt)}`}
          icon={<ReloadOutlined />}
          onClick={() => {
            clearLiveCache();
            setRefresh((v) => v + 1);
          }}
        >
          刷新数据
        </Button>
      </div>
      {error && (
        <Alert
          type="error"
          showIcon
          message={error}
          className="storage-alert"
        />
      )}
      {detailError && (
        <Alert
          type="error"
          showIcon
          message={detailError}
          className="storage-alert"
          action={
            <Button onClick={() => setRefresh((v) => v + 1)}>重试</Button>
          }
        />
      )}
      {sources.some((s) => s.status === "missing") && (
        <Alert
          type="warning"
          showIcon
          message="暂无个人微信会话记录。"
          className="storage-alert"
        />
      )}
      {[...new Set([...visited, route])].map((path) => (
        <div key={path} hidden={path !== route}>
          {pageFor(path)}
        </div>
      ))}
      <Modal
        title="恢复上下文备份"
        open={restoreOpen}
        okText="恢复"
        cancelText="取消"
        okButtonProps={{ disabled: !backupId }}
        onCancel={() => {
          setRestoreOpen(false);
          setBackupId(undefined);
        }}
        onOk={async () => {
          try {
            await mutate({ action: "restore", backupId });
            setRestoreOpen(false);
            setBackupId(undefined);
          } catch (e) {
            message.error((e as Error).message);
            throw e;
          }
        }}
      >
        <Select
          aria-label="选择备份"
          style={{ width: "100%" }}
          placeholder="选择备份时间"
          value={backupId}
          onChange={setBackupId}
          options={detail?.backups?.map((b) => ({
            value: b.id,
            label: date(b.createdAt),
          }))}
        />
        <Paragraph className="spaced">
          恢复会替换当前会话的历史与记忆，替换前自动保留备份。
        </Paragraph>
      </Modal>
    </>
  );
}
