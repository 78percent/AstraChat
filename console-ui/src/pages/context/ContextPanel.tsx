import { useEffect, useState } from "react";
import {
  Button,
  Card,
  Select,
  Space,
  Switch,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { ReloadOutlined } from "@ant-design/icons";
import { type LiveDetail, type LiveSession } from "../../api/live-data";
import { ReferenceContextLimit } from "../../reference-panels";
import type { Mutate } from "./types";
import { LiveHistory } from "./LiveHistory";
import { SummaryEditor, SessionSummary } from "./SummaryEditor";

const { Text } = Typography;

export function ContextPanel({
  sessions,
  selected,
  select,
  detail,
  loading,
  personaName,
  refresh,
  mutate,
  older,
  loadingOlder,
  clear,
  restore,
}: {
  sessions: LiveSession[];
  selected: string;
  select: (id: string) => void;
  detail: LiveDetail | null;
  loading: boolean;
  personaName: string;
  refresh: () => void;
  mutate: Mutate;
  older?: () => Promise<void>;
  loadingOlder?: boolean;
  clear: (backup: boolean) => void;
  restore: () => void;
}) {
  const [tab, setTab] = useState("history");
  const [backupBeforeClear, setBackupBeforeClear] = useState(true);
  const [kind, setKind] = useState<"group" | "private">(
    () => sessions.find((s) => s.id === selected)?.kind || "group",
  );
  const [owner, setOwner] = useState("");
  const session = sessions.find((s) => s.id === selected);
  useEffect(() => {
    if (session) setKind(session.kind);
    setOwner("");
  }, [selected, session?.kind]);
  const owners = [
    ...new Map(
      detail?.memberMemory?.entries
        .filter((e) => e.ownerId)
        .map((e) => [
          e.ownerId,
          { value: e.ownerId, label: e.ownerLabel || "成员" },
        ]),
    ).values(),
  ];
  const activeOwner = owners.some((o) => o.value === owner) ? owner : "";
  const controls = (
    <div className="context-filters">
      <Select
        aria-label="会话类型"
        value={kind}
        options={[
          { value: "group", label: "群聊" },
          { value: "private", label: "私聊" },
        ]}
        onChange={(value) => {
          setKind(value);
          setOwner("");
          select(
            sessions.find((s) => s.kind === value && s.activePersona)?.id ||
              sessions.find((s) => s.kind === value)?.id ||
              "",
          );
        }}
      />
      <Select
        aria-label="选择会话"
        className="context-session"
        value={session?.kind === kind ? selected : undefined}
        placeholder={kind === "group" ? "选择群聊" : "选择私聊"}
        options={sessions
          .filter((s) => s.kind === kind)
          .map((s) => ({
            value: s.id,
            label: `${s.peerLabel} · ${s.channelLabel}`,
          }))}
        onChange={select}
      />
      {tab === "memory" && kind === "group" && (
        <Select
          aria-label="选择群成员"
          className="context-member"
          value={activeOwner}
          onChange={setOwner}
          options={[{ value: "", label: "群共同记忆" }, ...owners]}
          disabled={!detail}
        />
      )}
      <Button
        className="context-refresh"
        icon={<ReloadOutlined />}
        onClick={refresh}
      >
        刷新
      </Button>
    </div>
  );
  return (
    <div className="context-workspace">
      <Tabs
        activeKey={tab}
        onChange={setTab}
        items={[
          { key: "history", label: "对话历史" },
          { key: "memory", label: "长期记忆" },
        ]}
      />
      {controls}
      {tab === "history" ? (
        <div className="context-layout">
          <Card
            className="context-history-card"
            title="对话历史"
            extra={<Tag>{personaName}</Tag>}
          >
            <LiveHistory
              key={selected}
              detail={detail}
              loading={loading}
              mutate={mutate}
              older={older}
              loadingOlder={loadingOlder}
            />
          </Card>
          <Card title="上下文设置" className="context-settings-card">
            <ReferenceContextLimit />
            <div className="context-actions">
              <div className="action-row clear-context-row">
                <Text strong>清空当前上下文</Text>
                <Space className="clear-context-controls" size={12}>
                  <Switch
                    aria-label="清空前备份"
                    checkedChildren="备份"
                    unCheckedChildren="不备份"
                    checked={backupBeforeClear}
                    onChange={setBackupBeforeClear}
                  />
                  <Button
                    danger
                    disabled={!detail}
                    onClick={() => clear(backupBeforeClear)}
                  >
                    清空
                  </Button>
                </Space>
              </div>
              <div className="action-row">
                <Text strong>恢复最近备份</Text>
                <Button disabled={!detail?.backups?.length} onClick={restore}>
                  恢复
                </Button>
              </div>
            </div>
          </Card>
        </div>
      ) : (
        <Card
          title={
            kind === "group"
              ? activeOwner
                ? `${owners.find((o) => o.value === activeOwner)?.label}的长期记忆`
                : "群共同记忆"
              : "私聊长期记忆"
          }
          className="context-memory-card"
        >
          {detail ? (
            <SummaryEditor
              key={`${detail.session.id}:${detail.session.version}:${kind === "group" ? activeOwner : "private"}`}
              detail={detail}
              mutate={mutate}
              selectedOwner={kind === "group" ? activeOwner : null}
              showSettings={false}
            />
          ) : (
            <SessionSummary detail={detail} loading={loading} />
          )}
        </Card>
      )}
    </div>
  );
}
