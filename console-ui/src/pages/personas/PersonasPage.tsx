import { useAccountApi } from "../../api/account-scope";
import { useEffect, useState } from "react";
import {
  App,
  Button,
  Card,
  Form,
  Input,
  Modal,
  Select,
  Space,
  Tag,
  Typography,
} from "antd";
import { EyeOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { type LiveBootstrap } from "../../api/live-data";
import { ReferenceImport } from "../../reference-panels";

const { Text, Paragraph } = Typography;

type CardInfo = {
  id: string;
  name: string;
  filename: string;
  revision: string;
  active: boolean;
};
export function RealPersonas({
  data,
  saved,
}: {
  data: LiveBootstrap;
  saved: () => void;
}) {
  const { writeControl } = useAccountApi();
  const { message, modal } = App.useApp();
  const [cards, setCards] = useState<CardInfo[]>([]),
    [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<CardInfo | "new" | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [form] = Form.useForm();
  useEffect(() => {
    let active = true;
    writeControl<{ personas: CardInfo[] }>({ op: "personas" })
      .then((r) => {
        if (active) setCards(r.personas);
      })
      .catch((e) => {
        if (active) message.error(e.message);
      });
    return () => {
      active = false;
    };
  }, [data.configVersion, writeControl, message]);
  const open = async (card: CardInfo | "new") => {
    if (card === "new") {
      form.setFieldsValue({ name: "", prompt: "" });
      setEditing(card);
      return;
    }
    setBusy(true);
    try {
      const result = await writeControl<CardInfo & { prompt: string }>({
        op: "persona_read",
        filename: card.filename,
      });
      form.setFieldsValue({ name: result.name, prompt: result.prompt });
      setEditing(card);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const remove = (card: CardInfo) => {
    const alternatives = cards.filter((c) => c.id !== card.id);
    if (card.active && !alternatives.length) {
      modal.info({
        title: "请先添加另一个角色",
        content: "机器人需要保留一个可用人设。",
        okText: "知道了",
      });
      return;
    }
    let replacement = alternatives[0]?.filename;
    modal.confirm({
      title: `删除“${card.name}”？`,
      content: (
        <>
          <Paragraph>角色卡将移入本地归档，已有会话记录保留。</Paragraph>
          {card.active && (
            <>
              <label className="field-label">切换到</label>
              <Select
                aria-label="删除后使用的角色"
                defaultValue={replacement}
                style={{ width: "100%" }}
                options={alternatives.map((c) => ({
                  value: c.filename,
                  label: c.name,
                }))}
                onChange={(value) => {
                  replacement = value;
                }}
              />
            </>
          )}
        </>
      ),
      okText: "删除",
      cancelText: "取消",
      okButtonProps: { danger: true },
      onOk: async () => {
        try {
          let configVersion = data.configVersion;
          if (card.active) {
            const result = await writeControl<{ configVersion: string }>({
              op: "persona_select",
              configVersion,
              filename: replacement,
            });
            configVersion = result.configVersion;
          }
          const result = await writeControl<{ personas: CardInfo[] }>({
            op: "persona_delete",
            configVersion,
            filename: card.filename,
          });
          setCards(result.personas);
          message.success("角色已删除");
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        } finally {
          saved();
        }
      },
    });
  };
  const save = async () => {
    let values;
    try {
      values = await form.validateFields();
    } catch {
      return;
    }
    setBusy(true);
    try {
      await writeControl({
        op: "persona_save",
        configVersion: data.configVersion,
        id: editing && editing !== "new" ? editing.id : undefined,
        ...values,
      });
      message.success("人设已保存");
      setEditing(null);
      saved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const select = (card: CardInfo) =>
    modal.confirm({
      title: `使用“${card.name}”？`,
      content: "不同角色使用各自的上下文；切回原角色可继续查看原来的记录。",
      okText: "使用",
      cancelText: "取消",
      onOk: async () => {
        try {
          await writeControl({
            op: "persona_select",
            configVersion: data.configVersion,
            filename: card.filename,
          });
          message.success("已切换人设");
          saved();
        } catch (e) {
          message.error((e as Error).message);
          throw e;
        }
      },
    });
  return (
    <>
      <div className="page-stack">
        <Card
          title="角色卡概览"
          extra={
            <Space wrap>
              <Button
                type="text"
                icon={<EyeOutlined />}
                onClick={() => setPreviewOpen(true)}
              >
                预览
              </Button>
              <Button type="text" icon={<ReloadOutlined />} onClick={saved}>
                重新加载
              </Button>
            </Space>
          }
        >
          <Paragraph>
            当前角色：<Text strong>{data.persona.name}</Text>
          </Paragraph>
          <Paragraph ellipsis={{ rows: 1 }}>{data.persona.prompt}</Paragraph>
        </Card>
        <div className="persona-columns">
          <Card
            title={`角色卡列表（${cards.length}）`}
            extra={
              <Button
                type="link"
                icon={<PlusOutlined />}
                disabled={busy}
                onClick={() => open("new")}
              >
                新建角色
              </Button>
            }
          >
            <div className="persona-list">
              {cards.map((card) => (
                <div className="persona-item" key={card.filename}>
                  <div className="persona-info">
                    <div className="persona-heading">
                      <Text strong>{card.name}</Text>
                      <Space size={8} wrap>
                        {card.active ? (
                          <Tag color="green">正在使用</Tag>
                        ) : (
                          <Button
                            type="link"
                            disabled={busy}
                            onClick={() => select(card)}
                          >
                            设为当前
                          </Button>
                        )}
                        <Button
                          type="link"
                          icon={<ReloadOutlined />}
                          disabled
                          title="从远端更新角色卡待接入"
                        >
                          更新
                        </Button>
                      </Space>
                    </div>
                    <Text className="persona-source">{card.filename}</Text>
                  </div>
                  <Space className="persona-actions" size={12}>
                    <Button
                      type="link"
                      disabled={busy}
                      onClick={() => open(card)}
                    >
                      编辑
                    </Button>
                    <Button
                      type="link"
                      danger
                      disabled={busy}
                      onClick={() => remove(card)}
                    >
                      删除
                    </Button>
                  </Space>
                </div>
              ))}
            </div>
          </Card>
          <div className="page-stack">
            <ReferenceImport />
            <Card
              title="人设内容"
              extra={
                <Button
                  type="link"
                  disabled={busy}
                  onClick={() => {
                    const card = cards.find((c) => c.active);
                    if (card) void open(card);
                  }}
                >
                  编辑
                </Button>
              }
            >
              <Input.TextArea
                aria-label="真实人设内容"
                readOnly
                value={data.persona.prompt}
                autoSize={{ minRows: 16, maxRows: 28 }}
                className="readonly-memory"
              />
              {data.persona.examples.length > 0 && (
                <div className="spaced">
                  <Text strong>示例对话</Text>
                  {data.persona.examples.map((item, index) => (
                    <Paragraph key={index}>
                      {item.role}：{item.content}
                    </Paragraph>
                  ))}
                </div>
              )}
            </Card>
          </div>
        </div>
      </div>
      <Modal
        title={data.persona.name}
        open={previewOpen}
        onCancel={() => setPreviewOpen(false)}
        footer={<Button onClick={() => setPreviewOpen(false)}>关闭</Button>}
        width={720}
      >
        <Paragraph className="preserve-lines">{data.persona.prompt}</Paragraph>
      </Modal>
      <Modal
        title={editing === "new" ? "新建角色" : "编辑人设"}
        open={editing !== null}
        width={720}
        confirmLoading={busy}
        okText="保存并使用"
        cancelText="取消"
        onOk={save}
        onCancel={() => {
          if (!busy) setEditing(null);
        }}
        closable={!busy}
        maskClosable={!busy}
      >
        <Form form={form} layout="vertical" disabled={busy}>
          <Form.Item
            name="name"
            label="角色名称"
            rules={[{ required: true, whitespace: true, max: 100 }]}
          >
            <Input maxLength={100} />
          </Form.Item>
          <Form.Item
            name="prompt"
            label="人设内容"
            rules={[{ required: true, whitespace: true }]}
          >
            <Input.TextArea rows={14} maxLength={32000} />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}
