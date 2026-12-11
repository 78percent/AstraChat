import { useAccountApi } from "../../api/account-scope";
import { useState } from "react";
import {
  Alert,
  App,
  Button,
  Card,
  DatePicker,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Spin,
  Switch,
  Table,
  Tag,
  Typography,
} from "antd";
import { PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import dayjs from "dayjs";

import { useFeatures } from "../../api/use-features";
import type { Scheduled, Run, Features } from "../../api/feature-types";

const { Text, Paragraph } = Typography;

const repeatLabels = { none: "仅一次", daily: "每天", weekly: "每周" };
const runLabels: Record<string, string> = {
  preparing: "生成中",
  dispatching: "发送中",
  api_accepted: "微信接口已接受",
  failed: "执行失败",
  unknown: "结果待确认",
  missed: "已错过",
  cancelled: "已取消",
};
const stamp = (at: number) => dayjs(at * 1000).format("YYYY-MM-DD HH:mm:ss");

export function RealSchedules({ active = true }: { active?: boolean }) {
  const { writeControl } = useAccountApi();
  const { message, modal } = App.useApp();
  const { data, setData, error, refresh } = useFeatures({ poll: true, active });
  const [editing, setEditing] = useState<Scheduled | "new" | null>(null),
    [busy, setBusy] = useState(false),
    [trash, setTrash] = useState(false),
    [preview, setPreview] = useState("");
  const [editingRevision, setEditingRevision] = useState(0);
  const [form] = Form.useForm();
  const mode = Form.useWatch("mode", form);
  const write = async (payload: object, revision = data?.revision) => {
    if (!data) return;
    setBusy(true);
    try {
      setData(
        await writeControl<Features>({ op: "features", revision, ...payload }),
      );
    } catch (e) {
      message.error((e as Error).message);
      throw e;
    } finally {
      setBusy(false);
    }
  };
  const open = (task: Scheduled | "new") => {
    setPreview("");
    setEditing(task);
    setEditingRevision(data?.revision ?? 0);
    form.setFieldsValue(
      task === "new"
        ? {
            mode: "fixed",
            content: "",
            targetId: data?.targets[0]?.id,
            at: dayjs().add(10, "minute").second(0),
            repeat: "none",
            enabled: true,
          }
        : { ...task, at: dayjs(task.at) },
    );
  };
  const values = async () => {
    const value = await form.validateFields();
    return {
      ...value,
      id: editing !== "new" && editing ? editing.id : undefined,
      at: value.at.format("YYYY-MM-DDTHH:mm:ss+08:00"),
    };
  };
  const submit = async () => {
    try {
      const task = await values();
      await write({ action: "save_task", task }, editingRevision);
      message.success("定时任务已保存");
      setEditing(null);
    } catch {
      /* Field/API feedback is already visible. */
    }
  };
  const previewMessage = async () => {
    let task;
    try {
      task = await values();
    } catch {
      return;
    }
    setBusy(true);
    setPreview("");
    try {
      const result = await writeControl<{ text: string }>({
        op: "features",
        action: "preview",
        task,
      });
      setPreview(result.text);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  if (!data)
    return error ? (
      <Alert
        type="error"
        showIcon
        message={error}
        action={<Button onClick={refresh}>重试</Button>}
      />
    ) : (
      <Card>
        <Spin />
      </Card>
    );
  return (
    <div className="page-stack">
      {error && <Alert type="error" showIcon message={error} />}
      <Card
        title="定时任务管理"
        extra={
          <Space wrap>
            <Tag color={data.deliveryReady ? "green" : "orange"}>
              {data.deliveryReady ? "微信已连接" : "微信未连接"}
            </Tag>
            <Switch
              checkedChildren="启用"
              unCheckedChildren="暂停"
              aria-label="启用定时服务"
              checked={data.schedulerEnabled}
              disabled={busy}
              onChange={(enabled) => {
                void write({ action: "scheduler", enabled }).catch(() => {});
              }}
            />
            <Button
              icon={<PlusOutlined />}
              type="primary"
              disabled={busy || !data.targets.length}
              onClick={() => open("new")}
            >
              新建任务
            </Button>
          </Space>
        }
      >
        {!data.schedulerEnabled && (
          <Alert
            type="info"
            showIcon
            message="定时服务已暂停，任务可继续编辑。"
            className="storage-alert"
          />
        )}
        <div className="section-toolbar">
          <Text type="secondary">
            北京时间 · 运行中执行，错过超过两分钟不补发
          </Text>
          <Button type="link" onClick={() => setTrash(!trash)}>
            {trash
              ? "返回任务"
              : `已删除（${data.tasks.filter((t) => t.deleted).length}）`}
          </Button>
        </div>
        <Table<Scheduled>
          rowKey="id"
          dataSource={data.tasks.filter((t) => t.deleted === trash)}
          scroll={{ x: 850 }}
          pagination={{ pageSize: 8, hideOnSinglePage: true }}
          columns={[
            {
              title: "接收会话",
              width: 190,
              render: (_, t) =>
                data.targets.find((v) => v.id === t.targetId)?.label ||
                "会话已不可用",
            },
            {
              title: "内容",
              render: (_, t) => (
                <>
                  <Tag>{t.mode === "fixed" ? "固定文字" : "人设生成"}</Tag>
                  <Paragraph ellipsis={{ rows: 2, expandable: true }}>
                    {t.content}
                  </Paragraph>
                </>
              ),
            },
            {
              title: "下次执行",
              width: 170,
              render: (_, t) => (t.nextRun ? stamp(t.nextRun) : "已结束"),
            },
            {
              title: "重复",
              width: 80,
              render: (_, t) => repeatLabels[t.repeat],
            },
            {
              title: "状态",
              width: 90,
              render: (_, t) => (
                <Switch
                  aria-label={`启用定时任务 ${t.id}`}
                  checked={t.enabled}
                  disabled={busy || trash}
                  onChange={(enabled) => {
                    void write({
                      action: "save_task",
                      task: { ...t, enabled },
                    }).catch(() => {});
                  }}
                />
              ),
            },
            {
              title: "操作",
              width: 130,
              render: (_, t) =>
                trash ? (
                  <Button
                    type="link"
                    disabled={busy}
                    onClick={() => {
                      void write({ action: "restore_task", id: t.id }).catch(
                        () => {},
                      );
                    }}
                  >
                    恢复
                  </Button>
                ) : (
                  <Space size={0}>
                    <Button type="link" disabled={busy} onClick={() => open(t)}>
                      编辑
                    </Button>
                    <Button
                      type="link"
                      danger
                      disabled={busy}
                      onClick={() =>
                        modal.confirm({
                          title: "删除定时任务？",
                          content: "删除后可从“已删除”中恢复。",
                          okText: "删除",
                          cancelText: "取消",
                          onOk: () =>
                            write({ action: "delete_task", id: t.id }),
                        })
                      }
                    >
                      删除
                    </Button>
                  </Space>
                ),
            },
          ]}
        />
      </Card>
      <Card
        title="执行记录"
        extra={
          <Button
            type="text"
            icon={<ReloadOutlined />}
            aria-label="刷新执行记录"
            onClick={refresh}
          />
        }
      >
        <Table<Run>
          rowKey="id"
          size="small"
          dataSource={data.runs}
          pagination={{ pageSize: 6, hideOnSinglePage: true }}
          columns={[
            { title: "计划时间", width: 175, render: (_, r) => stamp(r.at) },
            {
              title: "状态",
              width: 150,
              render: (_, r) => (
                <Tag
                  color={
                    r.status === "api_accepted"
                      ? "green"
                      : ["unknown", "failed"].includes(r.status)
                        ? "orange"
                        : undefined
                  }
                >
                  {runLabels[r.status] || r.status}
                </Tag>
              ),
            },
            {
              title: "消息",
              render: (_, r) => (
                <Paragraph ellipsis={{ rows: 2, expandable: true }}>
                  {r.text || "—"}
                </Paragraph>
              ),
            },
          ]}
        />
      </Card>
      <Modal
        title={editing === "new" ? "新建定时任务" : "编辑定时任务"}
        open={editing !== null}
        width={640}
        onCancel={() => {
          if (!busy) setEditing(null);
        }}
        onOk={submit}
        confirmLoading={busy}
        okText="保存任务"
        cancelText="取消"
        closable={!busy}
        maskClosable={!busy}
      >
        <Form form={form} layout="vertical" disabled={busy}>
          <Form.Item
            name="targetId"
            label="接收会话"
            rules={[{ required: true }]}
          >
            <Select
              options={data.targets.map((t) => ({
                value: t.id,
                label: t.label,
              }))}
            />
          </Form.Item>
          <Form.Item name="mode" label="消息方式" rules={[{ required: true }]}>
            <Select
              options={[
                { value: "fixed", label: "固定文字" },
                { value: "persona", label: "按人设生成" },
              ]}
              onChange={() => setPreview("")}
            />
          </Form.Item>
          <Form.Item
            name="content"
            label={mode === "persona" ? "生成要求" : "消息内容"}
            rules={[
              { required: true, whitespace: true },
              { max: mode === "persona" ? 800 : 125 },
            ]}
          >
            <Input.TextArea
              rows={4}
              maxLength={mode === "persona" ? 800 : 125}
              showCount
            />
          </Form.Item>
          {mode === "persona" && (
            <Paragraph type="secondary">
              执行时使用当前人设、世界书和此会话上下文。
            </Paragraph>
          )}
          <div className="two-fields">
            <Form.Item
              name="at"
              label="执行时间（北京时间）"
              rules={[{ required: true }]}
            >
              <DatePicker
                showTime
                format="YYYY-MM-DD HH:mm:ss"
                style={{ width: "100%" }}
              />
            </Form.Item>
            <Form.Item name="repeat" label="重复" rules={[{ required: true }]}>
              <Select
                options={Object.entries(repeatLabels).map(([value, label]) => ({
                  value,
                  label,
                }))}
              />
            </Form.Item>
          </div>
          <Form.Item name="enabled" label="任务状态" valuePropName="checked">
            <Switch checkedChildren="启用" unCheckedChildren="暂停" />
          </Form.Item>
        </Form>
        <Button loading={busy} disabled={busy} onClick={previewMessage}>
          预览消息
        </Button>
        {preview && (
          <Card size="small" className="spaced">
            <Paragraph>{preview}</Paragraph>
            <Text type="secondary">预览未发送</Text>
          </Card>
        )}
      </Modal>
    </div>
  );
}
