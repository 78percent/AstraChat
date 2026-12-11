import { useCallback, useEffect, useState } from "react";
import { Alert, App, Button, Card, Form, Input, Select, Space, Tag } from "antd";
import { accountPath, nativeRequest, type AccountConfiguration as Configuration } from "../../api/accounts";
import { clearLiveCache } from "../../api/live-data";

export function AccountConfiguration({ accountId, saved }: { accountId: string; saved?: () => void }) {
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [configuration, setConfiguration] = useState<Configuration | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const profile = Form.useWatch("profile", form) || configuration?.profile || "deepseek";
  const load = useCallback((signal?: AbortSignal) => nativeRequest<Configuration>(accountPath(accountId, "configuration"), undefined, signal)
    .then(value => {
      if (signal?.aborted) return;
      setConfiguration(value); setError("");
      form.setFieldsValue({ profile: value.profile, model: value.models[value.profile], apiKey: "" });
    }), [accountId, form]);
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal).catch(e => { if (!controller.signal.aborted) setError(e.message); });
    return () => controller.abort();
  }, [load]);
  const save = async () => {
    const values = await form.validateFields();
    setBusy(true);
    try {
      await nativeRequest(accountPath(accountId, "configuration"), {
        profile: values.profile, model: values.model.trim(),
        ...(values.apiKey?.trim() ? { apiKey: values.apiKey.trim() } : {}),
      });
      clearLiveCache(); await load(); saved?.(); message.success("账号模型配置已保存");
    } catch (e) { message.error((e as Error).message); }
    finally { setBusy(false); }
  };
  const credentials = configuration?.[profile as "deepseek" | "kouri"];
  return <Card title="账号模型配置" extra={<Tag color={credentials?.keyConfigured ? "green" : undefined}>{credentials?.keyConfigured ? "已配置" : "未配置"}</Tag>}>
    {error && <Alert type="error" showIcon message={error} action={<Button onClick={() => { void load().catch(e => setError(e.message)); }}>重试</Button>} />}
    <Form form={form} layout="vertical" disabled={busy || !configuration}>
      <div className="two-fields">
        <Form.Item name="profile" label="API 方案" rules={[{ required: true }]}>
          <Select options={[{ value: "deepseek", label: "DeepSeek" }, { value: "kouri", label: "Kouri" }]}
            onChange={value => form.setFieldsValue({ model: configuration?.models[value as "deepseek" | "kouri"] || "", apiKey: "" })} />
        </Form.Item>
        <Form.Item name="model" label="会话模型 ID" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item>
        <Form.Item name="apiKey" label="API Key"><Input.Password autoComplete="new-password" placeholder={credentials?.keyConfigured ? `留空保留 ${credentials.maskedKey || "已保存密钥"}` : "输入 API Key"} /></Form.Item>
      </div>
      <Space><Button type="primary" loading={busy} onClick={() => { void save().catch(() => {}); }}>保存模型配置</Button></Space>
    </Form>
  </Card>;
}
