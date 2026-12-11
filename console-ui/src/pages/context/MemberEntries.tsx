import { useState } from "react";
import { App, Button, Empty, Input, Space, Tag, Typography } from "antd";
import { type LiveDetail } from "../../api/live-data";
import type { Mutate } from "./types";

const { Paragraph } = Typography;

export function MemberEntries({
  entries,
  mutate,
  disabled,
}: {
  entries: NonNullable<LiveDetail["memberMemory"]>["entries"];
  mutate: Mutate;
  disabled: boolean;
}) {
  const { message, modal } = App.useApp();
  const [editing, setEditing] = useState(""),
    [text, setText] = useState(""),
    [busy, setBusy] = useState(false);
  const kinds: Record<string, string> = {
    preference: "偏好",
    fact: "事实",
    impression: "印象",
    event: "事件",
    temporary: "近期事件",
    historical: "历史事件",
  };
  const update = async (entry: (typeof entries)[number]) => {
    if (!text.trim()) return;
    setBusy(true);
    try {
      await mutate({
        action: "member_edit",
        entryId: entry.id,
        text,
        entryRevision: entry.revision,
      });
      setEditing("");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const forget = (entry: (typeof entries)[number]) =>
    modal.confirm({
      title: "忘记这条长期记忆？",
      content: "此操作删除长期记忆条目，聊天历史和备份仍保留。",
      okText: "忘记",
      cancelText: "取消",
      okButtonProps: { danger: true },
      onOk: async () => {
        setBusy(true);
        try {
          await mutate({
            action: "member_forget",
            entryId: entry.id,
            entryRevision: entry.revision,
          });
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        } finally {
          setBusy(false);
        }
      },
    });
  return (
    <div className="memory-entries">
      {entries.map((entry) => (
        <div className="memory-entry" key={entry.id}>
          <div className="memory-entry-body">
            <Tag>{kinds[entry.kind] || "记忆"}</Tag>
            {editing === entry.id ? (
              <Input.TextArea
                aria-label="记忆条目内容"
                value={text}
                onChange={(e) => setText(e.target.value)}
                autoSize={{ minRows: 2, maxRows: 8 }}
                maxLength={10000}
                disabled={busy || disabled}
              />
            ) : (
              <Paragraph className="context-text">{entry.content}</Paragraph>
            )}
          </div>
          <Space className="memory-entry-actions">
            {editing === entry.id ? (
              <>
                <Button
                  type="primary"
                  disabled={disabled || !text.trim()}
                  loading={busy}
                  onClick={() => update(entry)}
                >
                  保存条目
                </Button>
                <Button
                  disabled={busy || disabled}
                  onClick={() => setEditing("")}
                >
                  取消
                </Button>
              </>
            ) : (
              <>
                <Button
                  disabled={disabled || busy || !!editing}
                  onClick={() => {
                    setEditing(entry.id);
                    setText(entry.content);
                  }}
                >
                  编辑
                </Button>
                <Button
                  danger
                  disabled={disabled || busy || !!editing}
                  onClick={() => forget(entry)}
                >
                  忘记
                </Button>
              </>
            )}
          </Space>
        </div>
      ))}
      {!entries.length && (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="暂无自动记忆条目"
        />
      )}
    </div>
  );
}
