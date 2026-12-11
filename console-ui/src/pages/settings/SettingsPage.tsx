import { useAccountApi } from "../../api/account-scope";
import { useState } from "react";
import {
  App,
  AutoComplete,
  Button,
  Card,
  Form,
  Input,
  InputNumber,
  Select,
  Space,
  Typography,
} from "antd";
import {
  type LiveBootstrap,
  type ModelProfile,
  type ModelProfiles,
} from "../../api/live-data";
import { ModelConnection } from "./ModelConnection";
import { settingsValues } from "./form-values";
import {
  Pending,
  ReferenceAdvanced,
  ReferenceDanger,
  ReferenceSwitches,
  ReferenceWait,
} from "../../reference-panels";

const { Text } = Typography;

export function RealSettings({
  data,
  saved,
}: {
  data: LiveBootstrap;
  saved: () => void;
}) {
  const { accountId, writeControl } = useAccountApi();
  const { message } = App.useApp();
  const [form] = Form.useForm();
  const [profiles, setProfiles] = useState<ModelProfiles>(
    data.config.modelProfiles || {
      active: "deepseek",
      models: {
        deepseek: data.config.model || "deepseek-flash",
        kouri: "gemini-4-argon",
      },
      kouri: {
        baseUrl: "https://api.kouri.chat/v1",
        keyConfigured: false,
        maskedKey: "",
        keyRevision: "initial",
      },
    },
  );
  const [profile, setProfile] = useState<ModelProfile>(profiles.active);
  const [draftModels, setDraftModels] = useState(profiles.models);
  const watchedModel = Form.useWatch("model", form);
  const aggregationEnabled = Form.useWatch(["aggregation", "enabled"], form);
  const [busy, setBusy] = useState(false),
    [models, setModels] = useState<string[]>([
      data.config.model || "deepseek-flash",
    ]);
  const [catalogBusy, setCatalogBusy] = useState(false);
  const [visionModels, setVisionModels] = useState<string[]>([]);
  const [visionBusy, setVisionBusy] = useState<"catalog" | "test" | null>(null);
  const [testedVision, setTestedVision] = useState("");
  const visionModel = Form.useWatch(["vision", "model"], form);
  const visionEnabled = Form.useWatch(["vision", "enabled"], form);
  const [advanced, setAdvanced] = useState(false);
  const loadModels = async () => {
    setCatalogBusy(true);
    try {
      const result = await writeControl<{
        models: string[];
        catalogUnavailable?: boolean;
      }>({ op: "models", profile, model: form.getFieldValue("model") });
      setModels(result.models);
      if (result.catalogUnavailable)
        message.warning("暂时无法读取模型目录，可以手填模型 ID。");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setCatalogBusy(false);
    }
  };
  const loadVisionModels = async () => {
    setVisionBusy("catalog");
    try {
      const result = await writeControl<{
        models: string[];
        catalogUnavailable?: boolean;
        capabilityVerified?: boolean;
      }>({
        op: "vision_models",
        model: form.getFieldValue(["vision", "model"]) || "",
      });
      setVisionModels(result.models);
      if (result.catalogUnavailable)
        message.warning("暂时无法读取识图目录，可以手填模型 ID。");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setVisionBusy(null);
    }
  };
  const testVision = async () => {
    try {
      await form.validateFields([["vision", "model"]]);
    } catch {
      return;
    }
    const model = (form.getFieldValue(["vision", "model"]) || "").trim();
    if (!model) {
      form.setFields([
        { name: ["vision", "model"], errors: ["请填写识图模型 ID"] },
      ]);
      return;
    }
    setVisionBusy("test");
    setTestedVision("");
    try {
      const result = await writeControl<{ ok: boolean }>({
        op: "vision_test",
        model,
      });
      if (result.ok) {
        setTestedVision(model);
        message.success("识图测试通过");
      } else message.error("识图测试未成功，请检查模型或渠道。");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setVisionBusy(null);
    }
  };
  const switchProfile = (next: ModelProfile) => {
    setDraftModels((previous) => ({
      ...previous,
      [profile]: form.getFieldValue("model"),
    }));
    setProfile(next);
    setModels([]);
    form.setFieldValue("model", draftModels[next]);
  };
  const reset = () => {
    form.resetFields();
    setProfile(profiles.active);
    setDraftModels(profiles.models);
    setModels([]);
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
        op: "settings",
        configVersion: data.configVersion,
        ...values,
      });
      message.success("设置已保存");
      saved();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const field = (
    name: string,
    label: string,
    min: number,
    max: number,
    step = 1,
  ) => (
    <Form.Item
      key={name}
      name={["pacing", name]}
      label={label}
      rules={[{ required: true }]}
    >
      <InputNumber
        min={min}
        max={max}
        step={step}
        disabled={
          busy ||
          (!!aggregationEnabled &&
            ["first_delay_min", "first_delay_max"].includes(name))
        }
        style={{ width: "100%" }}
      />
    </Form.Item>
  );
  return (
    <Form
      form={form}
      layout="vertical"
      initialValues={settingsValues(data, profiles)}
      disabled={busy}
    >
      <div className="two-columns settings-columns reference-settings">
        <div className="page-stack">
          <Card
            title="个性化模型"
            extra={
              <Button type="link" loading={catalogBusy} onClick={loadModels}>
                读取可用模型
              </Button>
            }
          >
            <Form.Item name="profile" label="API 方案">
              <Select
                onChange={switchProfile}
                options={[
                  { value: "deepseek", label: "我的 DeepSeek API" },
                  { value: "kouri", label: "Kouri API" },
                ]}
              />
            </Form.Item>
            <div className="two-fields model-fields">
              <Form.Item
                name="model"
                label="会话模型 ID"
                extra={`当前生效：${profiles.active === "kouri" ? "Kouri" : "DeepSeek"} · ${data.config.model || "默认"}`}
                rules={[{ required: true }]}
              >
                <AutoComplete
                  options={[
                    ...new Set([...models, profiles.models[profile]]),
                  ].map((value) => ({ value }))}
                  placeholder={
                    profile === "kouri"
                      ? "gemini-4-argon"
                      : "输入 DeepSeek 模型名称"
                  }
                  filterOption={(input, option) =>
                    String(option?.value)
                      .toLowerCase()
                      .includes(input.toLowerCase())
                  }
                />
              </Form.Item>
              <Form.Item
                label={
                  <>
                    提醒模型 ID <Pending />
                  </>
                }
                htmlFor="pending-reminder-model"
              >
                <Input
                  id="pending-reminder-model"
                  disabled
                  placeholder="待接入"
                />
              </Form.Item>
              <Form.Item
                label={
                  <>
                    回退会话模型 ID <Pending />
                  </>
                }
                htmlFor="pending-fallback-model"
              >
                <Input
                  id="pending-fallback-model"
                  disabled
                  placeholder="待接入"
                />
              </Form.Item>
              <div className="empty-cell" />
              <Form.Item
                name={["vision", "model"]}
                label="识图模型 ID"
                dependencies={[["vision", "enabled"]]}
                rules={[
                  {
                    validator: (_, value) =>
                      !visionEnabled || String(value || "").trim()
                        ? Promise.resolve()
                        : Promise.reject(new Error("请填写识图模型 ID")),
                  },
                ]}
              >
                <AutoComplete
                  className="vision-model-select"
                  options={visionModels.map((value) => ({ value }))}
                  placeholder="选择或输入 Kouri 模型 ID"
                  filterOption={(input, option) =>
                    String(option?.value)
                      .toLowerCase()
                      .includes(input.toLowerCase())
                  }
                />
              </Form.Item>
              <Space wrap align="center">
                <Button
                  onClick={loadVisionModels}
                  disabled={!!visionBusy}
                  loading={visionBusy === "catalog"}
                >
                  读取识图模型
                </Button>
                <Button
                  onClick={testVision}
                  disabled={!!visionBusy}
                  loading={visionBusy === "test"}
                >
                  测试识图
                </Button>
                {testedVision && testedVision === visionModel?.trim() && (
                  <Text type="success" role="status">
                    测试通过
                  </Text>
                )}
              </Space>
            </div>
            <Space wrap>
              <Button type="primary" loading={busy} onClick={save}>
                保存方案
              </Button>
              <Button onClick={reset}>重置</Button>
              <Button onClick={() => setAdvanced(true)}>高级设置</Button>
            </Space>
          </Card>
          <ReferenceSwitches />
          <ReferenceWait
            busy={busy}
            save={save}
            reset={() =>
              form.setFieldValue("aggregation", {
                enabled: false,
                quiet_seconds: 7,
                max_seconds: 20,
              })
            }
          />
        </div>
        <div className="page-stack">
          {!accountId && <ModelConnection
            profiles={profiles}
            profile={profile}
            model={() => watchedModel || form.getFieldValue("model") || ""}
            changed={setProfiles}
          />}
          <ReferenceDanger />
        </div>
      </div>
      <div className="two-columns local-settings">
        <Card title="本机模型与回复">
          <div className="two-fields">
            <Form.Item
              name="searchModel"
              label="搜索模型"
            >
              <AutoComplete
                allowClear
                options={[
                  { value: "deepseek-chat" },
                  { value: "deepseek-reasoner" },
                  { value: "sonar" },
                  { value: "sonar-pro" },
                ]}
                placeholder="输入模型名称或选择预设"
              />
            </Form.Item>
            <Form.Item
              name="imageModel"
              label="生图模型"
              extra="待接入 · 保存后暂不调用"
            >
              <AutoComplete
                allowClear
                options={[
                  { value: "gpt-image-1" },
                  { value: "dall-e-3" },
                  { value: "black-forest-labs/FLUX.1-schnell" },
                ]}
                placeholder="输入模型名称或选择预设"
              />
            </Form.Item>
            <Form.Item
              name="contextLimit"
              label="模型最近对话轮数"
              rules={[{ required: true }]}
            >
              <InputNumber
                min={1}
                max={100}
                precision={0}
                style={{ width: "100%" }}
              />
            </Form.Item>
            <Form.Item
              name="nativeReplyProbability"
              label="桌面微信回复概率"
              rules={[{ required: true }]}
            >
              <InputNumber
                min={0}
                max={1}
                step={0.05}
                style={{ width: "100%" }}
              />
            </Form.Item>
            {field("max_bubbles", "最多气泡数", 1, 4)}
            {field("max_characters", "每次回复字数上限", 1, 125)}
          </div>
        </Card>
        <Card title="本机回复等待与频率">
          <div className="two-fields">
            {field("first_delay_min", "首条最短等待（秒）", 0, 60, 0.5)}
            {field("first_delay_max", "首条最长等待（秒）", 0.5, 60, 0.5)}
            {field("interval_min", "气泡最短间隔（秒）", 0, 60, 0.5)}
            {field("interval_max", "气泡最长间隔（秒）", 0.5, 60, 0.5)}
            {field("cooldown_seconds", "会话冷却（秒）", 0, 3600)}
            {field("window_seconds", "频率窗口（秒）", 1, 3600)}
            {field("max_rounds", "窗口内最多回复", 1, 100)}
          </div>
          <Space wrap className="form-actions">
            <Button type="primary" loading={busy} onClick={save}>
              保存
            </Button>
            <Button onClick={reset}>重置表单</Button>
          </Space>
        </Card>
      </div>
      <ReferenceAdvanced open={advanced} close={() => setAdvanced(false)} />
    </Form>
  );
}
