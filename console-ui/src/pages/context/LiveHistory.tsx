import { useState } from "react";
import {
  App,
  Button,
  Empty,
  Input,
  Modal,
  Pagination,
  Space,
  Spin,
  Tag,
  Typography,
} from "antd";
import { type LiveDetail } from "../../api/live-data";
import {
  groupHistory,
  historyPage,
  HISTORY_PAGE_SIZE,
  type HistoryRow,
} from "./conversation";
import type { Mutate } from "./types";
import { date } from "./format";

const { Text, Paragraph } = Typography;

export function LiveHistory({
  detail,
  loading,
  mutate,
  older,
  loadingOlder = false,
}: {
  detail: LiveDetail | null;
  loading: boolean;
  mutate: Mutate;
  older?: () => Promise<void>;
  loadingOlder?: boolean;
}) {
  const { message, modal } = App.useApp();
  const [editing, setEditing] = useState<HistoryRow[] | null>(null),
    [text, setText] = useState(""),
    [busy, setBusy] = useState(false);
  const [page, setPage] = useState(1);
  const groups = groupHistory(detail);
  const visible = historyPage(groups, page);
  const changePage = async (next: number) => {
    if (loadingOlder) return;
    if (next > visible.pages && detail?.nextBefore && older) await older();
    setPage(next);
  };
  const refs = (group: HistoryRow[]) =>
    group.map(({ sequence, index }) => ({ sequence, index }));
  const remove = (group: HistoryRow[]) =>
    modal.confirm({
      title: "删除这条消息？",
      content: "删除这张卡片中的内容，对方消息保留。可从备份中恢复。",
      okText: "删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          await mutate({
            action: "delete_group",
            role: group[0].role,
            messages: refs(group),
          });
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        }
      },
    });
  const save = async () => {
    if (!editing || !text.trim()) return;
    setBusy(true);
    try {
      await mutate({
        action: "edit_group",
        role: editing[0].role,
        messages: refs(editing),
        text,
      });
      setEditing(null);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Spin spinning={loading}>
        <div className="history-list">
          <div className="history-columns" aria-hidden="true">
            <span>角色</span>
            <span>内容</span>
            <span>操作</span>
          </div>
          {visible.rows.map((group) => (
            <article
              className={`message-card message-${group[0].role}`}
              key={group[0].id}
            >
              <div className="message-heading">
                <Tag
                  color={group[0].role === "assistant" ? "blue" : "green"}
                  title={group[0].displayName}
                  style={{
                    maxWidth: "100%",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {group[0].role === "assistant"
                    ? "AI"
                    : group[0].displayName || "用户"}
                </Tag>
              </div>
              <div className="message-content">
                <Text type="secondary" className="message-time">
                  {date(group[0].time)}
                </Text>
                <Paragraph
                  className="context-text"
                  ellipsis={{
                    rows: 4,
                    expandable: "collapsible",
                    symbol: (expanded) => (expanded ? "收起" : "展开全文"),
                  }}
                >
                  {group.map((row) => row.content).join("\n\n")}
                </Paragraph>
              </div>
              <div className="message-footer">
                <span>
                  {group.some((row) => row.edited) && (
                    <Text type="secondary">已编辑</Text>
                  )}
                </span>
                <Space className="message-controls" size={4}>
                  <Button
                    type="text"
                    aria-label={`编辑消息 ${group[0].id}`}
                    onClick={() => {
                      setEditing(group);
                      setText(group.map((row) => row.content).join("\n\n"));
                    }}
                  >
                    编辑
                  </Button>
                  <Button
                    type="text"
                    danger
                    aria-label={`删除消息 ${group[0].id}`}
                    onClick={() => remove(group)}
                  >
                    删除
                  </Button>
                </Space>
              </div>
            </article>
          ))}
          {!groups.length && !loading && (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="当前会话暂无对话记录"
            />
          )}
        </div>
      </Spin>
      {groups.length > 0 && (
        <div className="history-pagination">
          <Pagination
            aria-label="对话历史分页"
            current={visible.current}
            pageSize={HISTORY_PAGE_SIZE}
            total={groups.length + (detail?.nextBefore ? HISTORY_PAGE_SIZE : 0)}
            showSizeChanger={false}
            disabled={loading || loadingOlder}
            onChange={changePage}
          />
          {loadingOlder && <Spin size="small" />}
        </div>
      )}
      <Modal
        title={
          editing?.[0].role === "assistant"
            ? "编辑 AI 上下文"
            : "编辑用户上下文"
        }
        open={!!editing}
        onCancel={() => {
          if (!busy) setEditing(null);
        }}
        onOk={save}
        confirmLoading={busy}
        okText="保存到机器人"
        cancelText="取消"
        okButtonProps={{ disabled: !text.trim() }}
      >
        <Input.TextArea
          aria-label="上下文内容"
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={10}
          maxLength={100000}
          disabled={busy}
        />
      </Modal>
    </>
  );
}
