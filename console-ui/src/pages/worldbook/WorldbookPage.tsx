import { useAccountApi } from "../../api/account-scope";
import { useEffect, useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  Empty,
  Input,
  Select,
  Space,
  Spin,
  Switch,
  Typography,
} from "antd";
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  PlusOutlined,
  ReloadOutlined,
} from "@ant-design/icons";

import { useFeatures } from "../../api/use-features";
import type { Entry, Features } from "../../api/feature-types";

const { Text, Paragraph } = Typography;

export function RealWorldbook() {
  const { writeControl } = useAccountApi();
  const { message, modal } = App.useApp();
  const { data, setData, error, refresh } = useFeatures();
  const [entries, setEntries] = useState<Entry[]>([]),
    [expanded, setExpanded] = useState<string[]>([]),
    [busy, setBusy] = useState(false);
  useEffect(() => {
    if (data) setEntries(structuredClone(data.entries));
  }, [data]);
  const change = (id: string, patch: Partial<Entry>) =>
    setEntries((items) =>
      items.map((e) => (e.id === id ? { ...e, ...patch } : e)),
    );
  const move = (index: number, step: number) =>
    setEntries((items) => {
      const next = [...items];
      [next[index], next[index + step]] = [next[index + step], next[index]];
      return next;
    });
  const save = async () => {
    if (!data) return;
    setBusy(true);
    try {
      setData(
        await writeControl<Features>({
          op: "features",
          action: "worldbook",
          revision: data.revision,
          personaId: data.personaId,
          entries: entries.map((e) => ({
            ...e,
            keywords: e.keywords.map((k) => k.trim()).filter(Boolean),
          })),
        }),
      );
      message.success("世界书已保存");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Card
      title="世界书"
      extra={
        <Button
          type="text"
          aria-label="刷新世界书"
          icon={<ReloadOutlined />}
          disabled={busy}
          onClick={refresh}
        />
      }
    >
      <Paragraph type="secondary">
        可配置多条世界书，支持调整顺序（顺序越靠前，权重越高）。
      </Paragraph>
      {error && <Alert type="error" showIcon message={error} />}
      {!data ? (
        <Spin />
      ) : (
        <>
          <div className="world-list">
            {entries.map((entry, i) => (
              <div
                className={`world-item ${entry.enabled ? "" : "world-disabled"}`}
                key={entry.id}
              >
                <div className="world-heading">
                  <Text strong>{entry.title || `条目 ${i + 1}`}</Text>
                  <Switch
                    size="small"
                    checked={entry.enabled}
                    disabled={busy}
                    aria-label={`启用世界书条目 ${i + 1}`}
                    onChange={(enabled) => change(entry.id, { enabled })}
                  />
                  <Button
                    type="text"
                    size="small"
                    aria-label={`上移世界书条目 ${i + 1}`}
                    icon={<ArrowUpOutlined />}
                    disabled={busy || i === 0}
                    onClick={() => move(i, -1)}
                  />
                  <Button
                    type="text"
                    size="small"
                    aria-label={`下移世界书条目 ${i + 1}`}
                    icon={<ArrowDownOutlined />}
                    disabled={busy || i === entries.length - 1}
                    onClick={() => move(i, 1)}
                  />
                  <Button
                    type="link"
                    size="small"
                    onClick={() =>
                      setExpanded((prior) =>
                        prior.includes(entry.id)
                          ? prior.filter((id) => id !== entry.id)
                          : [...prior, entry.id],
                      )
                    }
                  >
                    {expanded.includes(entry.id) ? "收起" : "编辑"}
                  </Button>
                  <Button
                    type="link"
                    size="small"
                    danger
                    disabled={busy}
                    onClick={() =>
                      modal.confirm({
                        title: "删除世界书条目？",
                        content: "保存后生效。",
                        okText: "删除",
                        cancelText: "取消",
                        onOk: () =>
                          setEntries((prior) =>
                            prior.filter((e) => e.id !== entry.id),
                          ),
                      })
                    }
                  >
                    删除
                  </Button>
                </div>
                {expanded.includes(entry.id) && (
                  <div className="world-editor">
                    <label
                      className="field-label"
                      htmlFor={`world-title-${entry.id}`}
                    >
                      世界书条目（可选）
                    </label>
                    <Input
                      id={`world-title-${entry.id}`}
                      value={entry.title}
                      disabled={busy}
                      maxLength={100}
                      onChange={(e) =>
                        change(entry.id, { title: e.target.value })
                      }
                    />
                    <label
                      className="field-label required"
                      htmlFor={`world-content-${entry.id}`}
                    >
                      世界书内容
                    </label>
                    <Input.TextArea
                      id={`world-content-${entry.id}`}
                      value={entry.content}
                      disabled={busy}
                      rows={5}
                      maxLength={6000}
                      onChange={(e) =>
                        change(entry.id, { content: e.target.value })
                      }
                    />
                    <div className="two-fields spaced">
                      <div>
                        <label className="field-label">触发方式</label>
                        <Select
                          aria-label={`条目 ${i + 1} 触发方式`}
                          value={entry.mode}
                          disabled={busy}
                          style={{ width: "100%" }}
                          options={[
                            { value: "always", label: "始终生效" },
                            { value: "keyword", label: "关键词触发" },
                          ]}
                          onChange={(mode) => change(entry.id, { mode })}
                        />
                      </div>
                      <div>
                        <label className="field-label">插入位置</label>
                        <Select
                          aria-label={`条目 ${i + 1} 插入位置`}
                          value={entry.position}
                          disabled={busy}
                          style={{ width: "100%" }}
                          options={[
                            { value: "before", label: "人设之前" },
                            { value: "after", label: "人设之后" },
                          ]}
                          onChange={(position) =>
                            change(entry.id, { position })
                          }
                        />
                      </div>
                    </div>
                    {entry.mode === "keyword" && (
                      <>
                        <label
                          className="field-label"
                          htmlFor={`world-keys-${entry.id}`}
                        >
                          触发词（任一命中，以逗号分隔）
                        </label>
                        <Input
                          id={`world-keys-${entry.id}`}
                          disabled={busy}
                          value={entry.keywords.join(",")}
                          onChange={(e) =>
                            change(entry.id, {
                              keywords: e.target.value.split(/[,，]/),
                            })
                          }
                        />
                      </>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
          {!entries.length && (
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="当前人设暂无世界书"
            />
          )}
          <Button
            block
            type="dashed"
            icon={<PlusOutlined />}
            disabled={busy || entries.length >= 20}
            onClick={() => {
              const id = crypto.randomUUID();
              setEntries((prior) => [
                ...prior,
                {
                  id,
                  title: "",
                  content: "",
                  enabled: true,
                  mode: "always",
                  position: "after",
                  keywords: [],
                },
              ]);
              setExpanded((prior) => [...prior, id]);
            }}
          >
            新增世界书
          </Button>
          <Paragraph type="secondary" className="compact-hint">
            最多 20 条，当前 {entries.length} 条。
          </Paragraph>
          <Space className="form-actions">
            <Button type="primary" loading={busy} onClick={save}>
              保存
            </Button>
            <Button danger disabled title="批量删除待接入">
              删除
            </Button>
            <Button
              disabled={busy}
              onClick={() => setEntries(structuredClone(data.entries))}
            >
              重置
            </Button>
          </Space>
        </>
      )}
    </Card>
  );
}
