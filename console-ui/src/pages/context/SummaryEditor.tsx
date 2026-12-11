import { useState } from "react";
import {
  App,
  Button,
  Empty,
  Input,
  Select,
  Space,
  Spin,
  Typography,
} from "antd";
import { type LiveDetail } from "../../api/live-data";
import { ReferenceSummaryOptions } from "../../reference-panels";
import type { Mutate } from "./types";
import { MemberEntries } from "./MemberEntries";

const { Text, Paragraph } = Typography;

export function SessionSummary({
  detail,
  loading,
}: {
  detail: LiveDetail | null;
  loading: boolean;
}) {
  if (loading)
    return (
      <div className="live-loading">
        <Spin />
      </div>
    );
  if (!detail)
    return (
      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="请选择会话" />
    );
  return detail.summary ? (
    <Paragraph className="memory-preview">{detail.summary}</Paragraph>
  ) : (
    <Empty
      image={Empty.PRESENTED_IMAGE_SIMPLE}
      description="此会话尚无长期记忆摘要"
    />
  );
}

export function SummaryEditor({
  detail,
  mutate,
  selectedOwner,
  showSettings = true,
}: {
  detail: LiveDetail;
  mutate: Mutate;
  selectedOwner?: string | null;
  showSettings?: boolean;
}) {
  const { message } = App.useApp();
  const [text, setText] = useState(detail.summary),
    [busy, setBusy] = useState(false),
    [editing, setEditing] = useState(false);
  const memory = detail.memberMemory;
  const [enabled, setEnabled] = useState(memory?.settings.enabled ?? false);
  const [interval, setInterval] = useState<number | null>(
    memory?.settings.interval ?? 20,
  );
  const [localOwner, setOwner] = useState("");
  const owner = selectedOwner === undefined ? localOwner : selectedOwner;
  const owners = [
    ...new Map(
      memory?.entries
        .filter((entry) => entry.ownerId)
        .map((entry) => [
          entry.ownerId,
          { value: entry.ownerId, label: entry.ownerLabel || "成员" },
        ]),
    ).values(),
  ];
  const validInterval =
    interval !== null &&
    Number.isInteger(interval) &&
    interval >= 1 &&
    interval <= 100000;
  const settingsChanged =
    enabled !== memory?.settings.enabled ||
    interval !== memory?.settings.interval;
  const saveSettings = async () => {
    if (!memory || !validInterval) return;
    setBusy(true);
    try {
      await mutate({
        action: "member_settings",
        enabled,
        interval,
        expectedRevision: memory.settings.revision,
      });
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="memory-editor">
      {showSettings && (
        <>
          <ReferenceSummaryOptions
            enabled={enabled}
            interval={interval}
            disabled={busy || !memory}
            changeEnabled={setEnabled}
            changeInterval={setInterval}
          />
          {!validInterval && (
            <Text type="danger" role="alert">
              总结间隔必须是 1 到 100000 的整数
            </Text>
          )}
          {memory?.settings.last_error && (
            <Paragraph type="warning" role="status">
              {memory.settings.last_error === "summary_turn_exceeds_budget"
                ? "有一轮对话超过总结预算，现有记忆已保留。"
                : "上次自动总结未完成，现有记忆已保留。"}
            </Paragraph>
          )}
          <Space className="form-actions">
            <Button
              onClick={saveSettings}
              loading={busy}
              disabled={!memory || !validInterval || !settingsChanged}
            >
              保存总结设置
            </Button>
          </Space>
        </>
      )}
      {memory && selectedOwner === undefined && (
        <div className="history-toolbar">
          <Select
            aria-label="选择记忆对象"
            value={owner ?? ""}
            disabled={busy || editing}
            onChange={setOwner}
            options={[
              {
                value: "",
                label:
                  detail.session.kind === "group"
                    ? "群核心记忆"
                    : "会话核心记忆",
              },
              ...owners,
            ]}
            style={{ width: "100%" }}
          />
        </div>
      )}
      {!owner && (
        <>
          <label className="field-label" htmlFor="live-core-memory">
            手工核心记忆
          </label>
          <Input.TextArea
            id="live-core-memory"
            aria-label="核心记忆内容"
            rows={8}
            value={text}
            disabled={busy}
            readOnly={!editing}
            onClick={() => setEditing(true)}
            placeholder="填写需要长期保留的核心记忆"
            onChange={(e) => setText(e.target.value)}
          />
          <Space className="form-actions">
            <Button disabled={busy} onClick={() => setEditing(true)}>
              编辑
            </Button>
            <Button
              disabled={busy || !editing}
              onClick={() => {
                setText(detail.summary);
                setEditing(false);
              }}
            >
              取消
            </Button>
            <Button
              type="primary"
              disabled={!editing}
              loading={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await mutate({ action: "summary", text });
                  setEditing(false);
                } catch (e) {
                  message.error((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              保存
            </Button>
          </Space>
        </>
      )}
      {memory && (
        <MemberEntries
          key={owner ?? "private"}
          entries={memory.entries.filter(
            (entry) => owner === null || entry.ownerId === owner,
          )}
          mutate={mutate}
          disabled={busy || editing}
        />
      )}
    </div>
  );
}
