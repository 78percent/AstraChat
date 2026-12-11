export type NativeAccount = {
  id: string; self_id: string; name: string; connector: string;
  archived_at: string | number | null; login_state: string; runtime_state: string;
};
export type NativeRuntime = {
  account_id: string | null; state: string; session_id?: string | null;
  login_state: string; connection_state: string; reason?: string;
  target_account_id?: string | null;
};
export type NativeConversation = {
  id: string; account_id: string; kind: "private" | "group"; peer_id: string;
  source_name: string | null; remark: string; registered: boolean; enabled: boolean;
  first_seen_at?: string | number | null; last_seen_at?: string | number | null;
};
export type AccountsState = { accounts: NativeAccount[]; runtime: NativeRuntime };
export type NativeLoginSession = {
  self_id: string; display_name?: string | null; pid: number;
  registered_account_id?: string | null;
};
export type NativeLoginSessions = { sessions: NativeLoginSession[]; reason?: string };
export type LegacyPreview = {
  available: boolean; importable: boolean; imported?: boolean; reason?: string;
  selfId?: string; name?: string; counts?: { groups: number; private: number };
};
export type ApplicationState = "saved" | "applying" | "applied" | "failed";
export type AccountConfiguration = {
  profile: "deepseek" | "kouri";
  models: { deepseek: string; kouri: string };
  deepseek: { keyConfigured: boolean; maskedKey: string };
  kouri: { keyConfigured: boolean; maskedKey: string };
};
const nativeErrors: Record<string, string> = {
  invalid_account_id: "账号标识无效，请重新选择账号。",
  account_not_found: "账号不存在，请刷新账号列表。",
  account_archived: "账号已归档，请先恢复。",
  account_stop_required: "请先停止该账号，再执行此操作。",
  account_switch_required: "其他账号正在运行，请使用切换运行。",
  account_not_running: "该账号当前未运行。",
  account_not_logged_in: "请先登录对应微信账号。",
  account_status_unavailable: "暂时无法确定微信登录状态。",
  login_sessions_unavailable: "暂时无法读取微信登录账号，请稍后重新检测或手动添加。",
  invalid_self_id: "请输入有效的微信内部账号 ID。",
  invalid_peer_id: "请输入有效的微信内部 ID。",
  invalid_account_name: "请输入有效的账号显示名称，最多 200 字。",
  invalid_remark: "备注最多 200 字，不能包含控制字符。",
  conversation_kind_mismatch: "内部 ID 与所选对象类型不符。",
  invalid_conversation_kind: "请选择联系人或群聊。",
  self_conversation_forbidden: "不能把机器人自身登记为联系人。",
  conversation_not_found: "对象已变化，请刷新后重试。",
  conversation_not_registered: "请先登记对象，再开启响应。",
  runtime_busy: "账号正在启动、停止或切换，请稍候。",
  permissions_applying: "响应开关正在应用，请稍后再修改。",
  model_key_required: "请先保存所选 API 方案的密钥。",
  invalid_model_key: "请输入有效的 API Key，不要包含空格。",
  invalid_model_settings: "模型配置无效，请检查后重试。",
  invalid_model_profile: "请选择 DeepSeek 或 Kouri。",
  invalid_console_model: "请输入有效的模型 ID。",
  model_provider_required: "请先保存账号模型配置。",
  invalid_persona_path: "账号人设不可用，请重新选择人设。",
  persona_revision_mismatch: "人设文件已变化，请重新保存人设。",
  vision_model_key_required: "识图需要此账号的 Kouri API Key。",
  legacy_native_running: "旧微信机器人仍在运行，请先停止并导入已有账号。",
  native_runtime_owned: "原生微信运行环境正由其他实例使用。",
  native_runtime_missing: "账号运行环境尚未就绪。",
  native_container_unavailable: "无法连接原生微信容器服务。",
  native_container_operation_failed: "原生微信容器操作失败，请检查运行环境。",
  native_container_owner_mismatch: "容器不属于当前账号或运行会话，操作已停止。",
  native_container_not_running: "所属账号容器当前未运行。",
  native_container_in_use: "原生微信容器已被占用，请先停止现有实例。",
  native_container_stop_pending: "所属账号容器尚未确认停止，请稍后重试。",
  native_bridge_owner_mismatch: "消息桥不属于当前账号或运行会话，操作已停止。",
  native_quiesce_failed: "微信对话与记忆写入尚未确认结束。",
  offline_refresh_unavailable: "账号快照未能更新，请检查同步状态后重试。",
  runtime_operation_failed: "账号运行操作未完成，请检查运行环境。",
  runtime_recovered: "上次运行未正常结束，请先停止该账号后重新启动。",
  bridge_disconnected: "微信消息桥已断开，请停止账号后重新启动。",
  astrbot_not_ready: "机器人服务尚未就绪。",
  bridge_not_ready: "微信消息桥尚未就绪。",
  native_worker_exited: "微信消息桥已退出。",
  permissions_stop_pending: "正在等待响应队列停止，请稍候。",
  native_stop_pending: "微信消息桥尚未确认停止，请稍候。",
  native_cleanup_required: "原生微信停止未完成，请再次停止后重试。",
  final_snapshot_unavailable: "机器人已停止，最终快照未更新；请重新启动以同步数据。",
  offline_pending: "账号修改尚未应用，请检查同步状态。",
  expected_account_mismatch: "当前微信登录身份与所选账号不一致。",
  wechat_account_not_found: "未找到对应账号的微信登录会话。",
  account_not_ready: "对应微信账号尚未登录就绪。",
  legacy_configuration_missing: "未找到已有微信配置。",
  legacy_identity_missing: "已有配置缺少微信账号 ID。",
  legacy_identity_mismatch: "已有配置中的微信账号身份不一致。",
  legacy_conversations_invalid: "已有配置中的联系人或群 ID 无效。",
  legacy_native_stop_required: "请先停止已有微信机器人。",
  legacy_native_cleanup_required: "已有微信机器人尚未完成停止。",
  legacy_preview_unavailable: "暂时无法读取导入信息。",
  legacy_import_incomplete: "已有账号尚未完成导入，请重新执行导入。",
  legacy_configuration_invalid: "已有微信配置格式无效。",
  legacy_container_state_unknown: "无法确定旧机器人容器状态。",
  legacy_container_stop_required: "请先停止旧机器人容器。",
  legacy_container_state_changed: "旧机器人容器状态已变化，请重新导入。",
  legacy_export_changed: "导入期间旧数据发生变化，请重新导入。",
  legacy_export_unavailable: "无法导出旧微信数据，请检查旧服务状态。",
  legacy_export_too_large: "旧微信数据超出导入大小限制。",
  legacy_export_invalid: "旧微信数据导出文件无效。",
  legacy_model_configuration_incomplete: "旧模型配置不完整，请补齐配置后导入。",
  legacy_import_destination_changed: "导入目标数据已变化，操作已停止。",
  legacy_import_stage_changed: "导入暂存数据已变化，请重新导入。",
  legacy_native_disable_failed: "旧微信机器人未能关闭，导入未完成。",
  legacy_native_reenabled: "旧微信机器人已重新启用，请停止后再导入。",
  legacy_import_account_already_initialized: "该账号已有独立配置，请使用现有账号。",
  legacy_confirmation_required: "请先确认已有账号导入。",
  legacy_import_confirmation_required: "请先确认已有账号导入。",
};
export const nativeErrorMessage = (code: string) => nativeErrors[code] || code;
export async function nativeRequest<T>(path: string, payload?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`/api/native/${path}`, {
    method: payload ? "POST" : "GET", cache: "no-store", credentials: "omit",
    headers: { "X-Console-Read": "1", ...(payload ? { "X-Console-Write": "1", "Content-Type": "application/json" } : {}) },
    ...(payload ? { body: JSON.stringify(payload) } : {}),
    signal: signal || AbortSignal.timeout(120000),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(nativeErrorMessage(data.message || data.reason || data.error || "账号操作失败，请刷新重试。"));
  return data as T;
}
export const accountPath = (id: string, suffix: string) => `accounts/${encodeURIComponent(id)}/${suffix}`;
export const nativeControl = <T = Record<string, unknown>>(payload: object) => nativeRequest<T>("control", payload);
