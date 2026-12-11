import { useEffect, useState } from "react";
import { Alert, App, Button, Card, Descriptions, Empty, Form, Input, Modal, Popconfirm, Select, Space, Switch, Table, Tabs, Tag } from "antd";
import { accountPath, nativeControl, nativeRequest, nativeErrorMessage, type AccountsState, type ApplicationState, type NativeAccount, type NativeConversation, type LegacyPreview } from "../../api/accounts";
import { AccountConfiguration } from "./AccountConfiguration";

const runtimeNames: Record<string, string> = { stopped: "已停止", starting: "启动中", running: "运行中", stopping: "停止中", failed: "失败", switching: "切换中", degraded: "连接异常", stop_failed: "停止失败" };
const loginNames: Record<string, string> = { logged_in: "已登录", logged_out: "未登录", unknown: "状态未知", online: "已登录", offline: "未登录" };
const applicationNames: Record<ApplicationState, string> = { saved: "已保存", applying: "正在应用", applied: "已应用", failed: "应用失败" };

export function AccountsPage({ data, accountId, select, refresh, error }: {
  data: AccountsState | null; accountId: string | null; select: (id: string | null) => void; refresh: () => Promise<void>; error: string;
}) {
  const { message, modal } = App.useApp();
  const [editing, setEditing] = useState<NativeAccount | "new" | null>(null);
  const [busy, setBusy] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const [form] = Form.useForm();
  const account = data?.accounts.find(a => a.id === accountId);
  const run = async (op: string, target: NativeAccount) => {
    setBusy(`${op}:${target.id}`);
    try { await nativeControl({ op, accountId: target.id }); await refresh(); }
    catch (e) { message.error((e as Error).message); }
    finally { setBusy(""); }
  };
  const save = async () => {
    const values = await form.validateFields(); setBusy("save");
    try {
      const result = await nativeControl<{ account: NativeAccount }>({ op: editing === "new" ? "register_account" : "rename_account", accountId: editing && editing !== "new" ? editing.id : undefined, selfId: values.selfId?.trim(), name: values.name.trim() });
      setEditing(null); await refresh(); select(result.account.id);
    } catch (e) { message.error((e as Error).message); }
    finally { setBusy(""); }
  };
  const importLegacy = async () => {
    setBusy("preview");
    try {
      const preview = await nativeRequest<LegacyPreview>("legacy-preview");
      modal.confirm({ title: "导入已有微信账号", okText: "确认导入", cancelText: "取消", okButtonProps: { disabled: preview.importable !== true },
        content: <Descriptions column={1} size="small" items={[
          { key: "account", label: "账号", children: preview.selfId || "—" },
          { key: "groups", label: "群聊", children: preview.counts?.groups ?? "—" },
          { key: "private", label: "联系人", children: preview.counts?.private ?? "—" },
          { key: "state", label: "状态", children: preview.reason ? nativeErrorMessage(preview.reason) : preview.imported ? "已导入" : preview.importable ? "可导入" : "不可导入" },
        ]} />,
        onOk: async () => {
          const result = await nativeControl<{ account: NativeAccount }>({ op: "import_legacy", confirmed: true });
          await refresh(); if (result.account) select(result.account.id);
        },
      });
    } catch (e) { message.error((e as Error).message); }
    finally { setBusy(""); }
  };
  const transitioning = !!data?.runtime.target_account_id || ["starting", "stopping", "switching"].includes(data?.runtime.state || "");
  return <div className="page-stack">
    {error && <Alert type="error" showIcon message={error} />}
    <Card title="微信账号" extra={<Space wrap>
      <Button onClick={() => { setEditing("new"); form.setFieldsValue({ selfId: "", name: "" }); }}>登记账号</Button>
      <Button loading={busy === "preview"} disabled={!!busy} onClick={importLegacy}>导入已有账号</Button>
      <Button onClick={() => setShowArchived(value => !value)}>{showArchived ? "查看正常账号" : "查看归档"}</Button>
      <Button onClick={() => { void refresh(); }}>刷新</Button>
    </Space>}>
      <Table<NativeAccount> rowKey="id" pagination={false} loading={!data && !error} scroll={{ x: 800 }} dataSource={data?.accounts.filter(a => !!a.archived_at === showArchived)} columns={[
        { title: "账号", key: "name", render: (_, item) => <Button type={item.id === accountId ? "primary" : "link"} onClick={() => select(item.id)}>{item.name || item.self_id}</Button> },
        { title: "微信内部 ID", dataIndex: "self_id" },
        { title: "微信登录", key: "login", render: (_, item) => loginNames[item.login_state] || "状态未知" },
        { title: "机器人", key: "runtime", render: (_, item) => <Tag>{runtimeNames[item.id === data?.runtime.account_id ? data.runtime.state : item.runtime_state] || "状态未知"}</Tag> },
        { title: "操作", key: "actions", render: (_, item) => <Space wrap>
          {item.archived_at ? <Button disabled={!!busy} onClick={async () => {
            setBusy(`restore:${item.id}`);
            try { await nativeControl({ op: "register_account", selfId: item.self_id, name: item.name }); await refresh(); select(item.id); }
            catch (e) { message.error((e as Error).message); } finally { setBusy(""); }
          }}>恢复</Button> : <>
            <Button disabled={!!busy || transitioning} onClick={() => {
              if (data?.runtime.account_id === item.id && data.runtime.state !== "stopped") void run("stop", item);
              else if (data?.runtime.account_id && data.runtime.account_id !== item.id && data.runtime.state !== "stopped") modal.confirm({ title: `停止当前账号并启动 ${item.name || item.self_id}？`, okText: "切换运行", cancelText: "取消", onOk: () => run("switch", item) });
              else void run("start", item);
            }}>{data?.runtime.account_id === item.id && data.runtime.state !== "stopped" ? "停止" : "启动"}</Button>
            <Button onClick={() => { setEditing(item); form.setFieldsValue({ name: item.name }); }}>重命名</Button>
            <Popconfirm title="归档账号并保留历史？" onConfirm={() => run("archive_account", item)} okText="归档" cancelText="取消"><Button disabled={!!busy || transitioning || (item.id === data?.runtime.account_id && data.runtime.state !== "stopped")}>归档</Button></Popconfirm>
          </>}
        </Space> },
      ]} />
      {data?.runtime.reason && <Alert style={{ marginTop: 16 }} type="warning" showIcon message={nativeErrorMessage(data.runtime.reason)} />}
    </Card>
    {account && !account.archived_at ? <AccountConversations key={account.id} account={account} /> : <Empty description={account?.archived_at ? "账号已归档" : "选择微信账号"} />}
    {account && !account.archived_at && <AccountConfiguration key={`config:${account.id}`} accountId={account.id} />}
    <Modal title={editing === "new" ? "登记微信账号" : "重命名账号"} open={!!editing} confirmLoading={busy === "save"} onCancel={() => setEditing(null)} onOk={() => { void save().catch(() => {}); }} okText="保存" cancelText="取消">
      <Form form={form} layout="vertical">{editing === "new" && <Form.Item name="selfId" label="微信内部 ID" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item>}<Form.Item name="name" label="显示名称" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item></Form>
    </Modal>
  </div>;
}

function AccountConversations({ account }: { account: NativeAccount }) {
  const { message } = App.useApp();
  const [items, setItems] = useState<NativeConversation[]>([]);
  const [registered, setRegistered] = useState(true);
  const [kind, setKind] = useState("all");
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  const [application, setApplication] = useState<ApplicationState | null>(null);
  const [busy, setBusy] = useState("");
  const [editing, setEditing] = useState<NativeConversation | "new" | null>(null);
  const [version, setVersion] = useState(0);
  const [form] = Form.useForm();
  useEffect(() => {
    const controller = new AbortController(); let timer: number;
    const load = async () => {
      try {
        const value = await nativeRequest<{ conversations: NativeConversation[]; application: ApplicationState }>(accountPath(account.id, `conversations?registered=${registered}`), undefined, controller.signal);
        if (!controller.signal.aborted) { setItems(value.conversations); setApplication(value.application); setError(""); }
      } catch (e) { if (!controller.signal.aborted) setError((e as Error).message); }
      if (!controller.signal.aborted) timer = window.setTimeout(load, 4000);
    };
    setItems([]); void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [account.id, registered, version]);
  const write = async (op: string, payload: object, id: string) => {
    setBusy(id);
    try {
      const result = await nativeControl<{ application: ApplicationState }>({ op, accountId: account.id, ...payload });
      setApplication(result.application); setVersion(v => v + 1); return true;
    } catch (e) { message.error((e as Error).message); return false; }
    finally { setBusy(""); }
  };
  const open = (item: NativeConversation | "new") => {
    setEditing(item); form.setFieldsValue(item === "new" ? { kind: "private", peerId: "", remark: "" } : { kind: item.kind, peerId: item.peer_id, remark: item.remark });
  };
  const save = async () => {
    const values = await form.validateFields();
    const payload = editing === "new" ? { kind: values.kind, peerId: values.peerId.trim(), remark: values.remark?.trim() || "" } : { conversationId: editing?.id, remark: values.remark?.trim() || "" };
    if (await write(editing === "new" ? "register_conversation" : "update_conversation", payload, "save")) setEditing(null);
  };
  const history = (item: NativeConversation, page: string) => {
    window.location.hash = `${page}?accountId=${encodeURIComponent(account.id)}&kind=${item.kind}&peerId=${encodeURIComponent(item.peer_id)}`;
  };
  return <Card title={account.name || account.self_id} extra={<Space>{application && <Tag color={application === "failed" ? "red" : application === "applied" ? "green" : undefined}>{applicationNames[application]}</Tag>}<Button onClick={() => open("new")}>添加对象</Button></Space>}>
    {error && <Alert type="error" showIcon message={error} />}
    <Tabs activeKey={registered ? "registered" : "discovered"} onChange={key => { setRegistered(key === "registered"); setItems([]); }} items={[{ key: "registered", label: "已登记" }, { key: "discovered", label: "已发现" }]} />
    <Space wrap style={{ marginBottom: 16 }}><Select aria-label="对象类型" value={kind} onChange={setKind} style={{ width: 130 }} options={[{ value: "all", label: "所有类型" }, { value: "private", label: "联系人" }, { value: "group", label: "群聊" }]} /><Input.Search aria-label="搜索对象" placeholder="搜索名称、备注或 ID" value={search} onChange={e => setSearch(e.target.value)} allowClear /></Space>
    <Table<NativeConversation> rowKey="id" pagination={{ pageSize: 10 }} scroll={{ x: 760 }} dataSource={items.filter(item => (kind === "all" || kind === item.kind) && `${item.remark} ${item.source_name} ${item.peer_id}`.toLowerCase().includes(search.toLowerCase()))} columns={[
      { title: "对象", key: "name", render: (_, item) => item.remark || item.source_name || item.peer_id },
      { title: "类型", key: "kind", render: (_, item) => item.kind === "group" ? "群聊" : "联系人" },
      { title: "微信内部 ID", dataIndex: "peer_id" },
      { title: "识别", key: "seen", render: (_, item) => item.last_seen_at ? "已识别" : "待识别" },
      ...(registered ? [{ title: "响应", key: "enabled", render: (_: unknown, item: NativeConversation) => <Switch checked={item.enabled} loading={busy === item.id} disabled={!!busy || application === "applying"} onChange={enabled => { void write("update_conversation", { conversationId: item.id, enabled }, item.id); }} /> }] : []),
      { title: "操作", key: "actions", render: (_, item) => <Space wrap>{registered ? <>
        <Button type="link" onClick={() => open(item)}>备注</Button><Button type="link" onClick={() => history(item, "/context")}>上下文</Button><Button type="link" onClick={() => history(item, "/memory")}>记忆</Button>
        <Popconfirm title="移除登记并保留上下文与记忆？" okText="移除" cancelText="取消" onConfirm={() => write("remove_conversation", { conversationId: item.id }, item.id)}><Button type="link" danger disabled={!!busy || application === "applying"}>移除</Button></Popconfirm>
      </> : <Button disabled={!!busy} onClick={() => { void write("register_conversation", { kind: item.kind, peerId: item.peer_id }, item.id); }}>登记</Button>}</Space> },
    ]} />
    <Modal title={editing === "new" ? "添加对象" : "修改备注"} open={!!editing} onCancel={() => setEditing(null)} onOk={() => { void save().catch(() => {}); }} confirmLoading={busy === "save"} okText="保存" cancelText="取消">
      <Form form={form} layout="vertical">{editing === "new" && <><Form.Item name="kind" label="类型" rules={[{ required: true }]}><Select options={[{ value: "private", label: "联系人" }, { value: "group", label: "群聊" }]} /></Form.Item><Form.Item name="peerId" label="微信内部 ID" rules={[{ required: true, whitespace: true }, { validator: (_, value) => {
        const id = String(value || "").trim(); const group = form.getFieldValue("kind") === "group";
        if (group !== id.endsWith("@chatroom")) return Promise.reject(new Error(group ? "群 ID 需要 @chatroom 后缀" : "请选择群聊类型"));
        if (!group && id === account.self_id) return Promise.reject(new Error("不能添加机器人自身"));
        return Promise.resolve();
      } }]} dependencies={["kind"]}><Input /></Form.Item></>}<Form.Item name="remark" label="备注"><Input /></Form.Item></Form>
    </Modal>
  </Card>;
}
