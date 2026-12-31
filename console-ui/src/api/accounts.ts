import { isRawErrorCode, parseJsonSafe, resolveErrorMessage } from "./http";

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

const FALLBACK_NATIVE_ERROR = "操作未完成，请稍后重试。";

const nativeErrors: Record<string, string> = {
  invalid_account_id: "账号信息无效，请重新选择账号。",
  account_not_found: "找不到这个账号，请刷新列表后重试。",
  account_archived: "该账号已归档，请先恢复后再操作。",
  account_stop_required: "请先停止该账号的机器人，再执行此操作。",
  account_switch_required: "其他账号正在运行，请使用“切换运行”。",
  account_not_running: "该账号当前未运行。",
  account_not_logged_in: "请先在电脑上登录对应的微信账号。",
  account_status_unavailable: "暂时无法确认微信登录状态，请稍后重试。",
  login_sessions_unavailable: "暂时无法检测已登录的微信，请稍后重新检测或手动添加。",
  invalid_self_id: "请输入有效的微信账号 ID。",
  invalid_peer_id: "请输入有效的微信联系人或群聊 ID。",
  invalid_account_name: "请输入有效的显示名称（最多 200 字）。",
  invalid_remark: "备注最多 200 字，不能包含特殊控制字符。",
  conversation_kind_mismatch: "填写的 ID 与所选类型（私信/群聊）不匹配。",
  invalid_conversation_kind: "请选择私信或群聊。",
  self_conversation_forbidden: "不能把机器人自己的微信号添加为联系人。",
  conversation_not_found: "该联系人信息已变化，请刷新后重试。",
  conversation_not_registered: "请先添加该联系人，再开启自动回复。",
  revision_conflict: "数据已被其他操作更新，本次未覆盖；请刷新后重试。",
  runtime_busy: "机器人正在启动、停止或切换，请稍候片刻。",
  permissions_applying: "回复开关正在生效中，请稍后再修改。",
  model_key_required: "请先保存所选 API 方案的密钥。",
  invalid_model_key: "请输入有效的 API Key，不能包含空格。",
  invalid_model_settings: "模型配置有误，请检查后重试。",
  invalid_model_profile: "请选择 DeepSeek 或 Kouri 方案。",
  invalid_console_model: "请输入有效的模型 ID。",
  model_provider_required: "请先保存该账号的模型配置。",
  invalid_persona_path: "当前角色文件不可用，请重新选择角色。",
  persona_revision_mismatch: "角色内容已被修改，请刷新后重新保存。",
  vision_model_key_required: "开启识图前，请先为此账号保存 Kouri API Key。",
  legacy_native_running: "原有微信机器人仍在运行，请先停止后再导入。",
  native_runtime_owned: "微信运行环境正被另一个实例占用，请先关闭后再试。",
  native_runtime_missing: "账号运行环境尚未就绪，请稍后重试。",
  contact_cache_unavailable: "暂时无法读取微信联系人缓存，请确认微信已登录且版本受支持，或手动添加。",
  expected_account_not_logged_in: "本机当前登录的微信与所选账号不一致，请切换微信账号后再检测。",
  native_container_unavailable: "无法连接机器人服务，请确认 Docker 正在运行。",
  native_container_operation_failed: "机器人服务启动或操作失败，请检查 Docker 状态后重试。",
  native_container_owner_mismatch: "机器人运行会话已变化，已中止操作，请刷新后重试。",
  native_container_not_running: "该账号的机器人服务当前未运行。",
  native_container_in_use: "机器人服务已被占用，请先停止当前运行的实例。",
  native_container_stop_pending: "机器人服务正在停止中，请稍后再试。",
  native_bridge_owner_mismatch: "微信连接状态已变化，已中止操作，请刷新后重试。",
  native_quiesce_failed: "聊天和记忆仍在保存中，请稍后再试。",
  offline_refresh_unavailable: "本机配置同步失败，请检查同步状态后重试。",
  runtime_operation_failed: "机器人操作未完成，请检查运行环境后重试。",
  runtime_recovered: "上次运行未正常结束，请先停止该账号后再重新启动。",
  bridge_disconnected: "微信连接已断开，请停止后重新启动机器人。",
  astrbot_not_ready: "机器人回复服务尚未就绪，请稍候。",
  bridge_not_ready: "微信连接尚未就绪，请稍候。",
  native_worker_exited: "微信连接已意外退出，请重新启动机器人。",
  permissions_stop_pending: "正在等待消息处理结束，请稍候。",
  native_stop_pending: "微信连接正在停止，请稍候。",
  native_cleanup_required: "上次停止尚未清理完成，请再点一次“停止机器人”后重试。",
  final_snapshot_unavailable: "机器人已停止，但最新数据未同步完；重新启动后会自动同步。",
  offline_pending: "还有待同步的本机修改，请先处理同步状态。",
  expected_account_mismatch: "电脑上当前登录的微信与所选账号不一致。",
  wechat_account_not_found: "未检测到该账号对应的电脑端微信，请先登录微信。",
  account_not_ready: "对应微信账号尚未登录就绪，请稍后重试。",
  legacy_configuration_missing: "未找到原有微信配置。",
  legacy_identity_missing: "原有配置缺少微信账号信息，无法导入。",
  legacy_identity_mismatch: "原有配置中的微信账号信息不一致。",
  legacy_conversations_invalid: "原有配置中存在无效的联系人或群聊 ID。",
  legacy_native_stop_required: "请先停止原有微信机器人。",
  legacy_native_cleanup_required: "原有微信机器人尚未完全停止，请稍后重试。",
  legacy_preview_unavailable: "暂时无法读取原有配置的导入信息。",
  legacy_import_incomplete: "上次导入未完成，请重新执行导入。",
  legacy_configuration_invalid: "原有微信配置格式有误，无法读取。",
  legacy_container_state_unknown: "无法确认旧机器人的运行状态，请检查 Docker。",
  legacy_container_stop_required: "请先停止原有机器人服务。",
  legacy_container_state_changed: "原有机器人状态已变化，请重新执行导入。",
  legacy_export_changed: "导入期间原有数据发生变化，请重新导入。",
  legacy_export_unavailable: "无法读取原有微信数据，请检查服务状态。",
  legacy_export_too_large: "原有微信数据超出导入大小限制。",
  legacy_export_invalid: "原有微信数据导出内容无效。",
  legacy_model_configuration_incomplete: "原有模型配置不完整，请补齐后再导入。",
  legacy_import_destination_changed: "导入目标数据已变化，操作已中止。",
  legacy_import_stage_changed: "导入临时数据已变化，请重新导入。",
  legacy_native_disable_failed: "未能关闭原有微信机器人，导入未完成。",
  legacy_native_reenabled: "原有微信机器人已重新开启，请停止后再导入。",
  legacy_import_account_already_initialized: "该账号已有独立配置，请直接选择现有账号。",
  legacy_confirmation_required: "请先确认导入操作。",
  legacy_import_confirmation_required: "请先确认导入操作。",
};

export const lookupNativeError = (code: string): string | undefined => nativeErrors[code];

export const nativeErrorMessage = (code: string): string => {
  const trimmed = code.trim();
  if (!trimmed) return "";
  const mapped = nativeErrors[trimmed];
  if (mapped) return mapped;
  if (isRawErrorCode(trimmed)) {
    console.warn("[AstraChat] Unmapped native error:", trimmed);
    return FALLBACK_NATIVE_ERROR;
  }
  return trimmed;
};

export async function nativeRequest<T>(path: string, payload?: object, signal?: AbortSignal): Promise<T> {
  let response: Response;
  let data: Record<string, unknown> | null;
  try {
    response = await fetch(`/api/native/${path}`, {
      method: payload ? "POST" : "GET", cache: "no-store", credentials: "omit",
      headers: { "X-Console-Read": "1", ...(payload ? { "X-Console-Write": "1", "Content-Type": "application/json" } : {}) },
      ...(payload ? { body: JSON.stringify(payload) } : {}),
      signal: signal || AbortSignal.timeout(120000),
    });
    data = await parseJsonSafe<Record<string, unknown>>(response);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    if (error instanceof DOMException && error.name === "TimeoutError") {
      throw new Error("请求超时，请稍后重试。");
    }
    throw new Error("无法连接本地控制台服务，请确认启动器正在运行。");
  }
  if (!response.ok) {
    throw new Error(resolveErrorMessage(data, lookupNativeError, "账号操作失败，请稍后刷新重试。"));
  }
  if (!data) {
    throw new Error("本地控制台返回了异常响应，请刷新重试。");
  }
  return data as T;
}

export const accountPath = (id: string, suffix: string) => `accounts/${encodeURIComponent(id)}/${suffix}`;
export const nativeControl = <T = Record<string, unknown>>(payload: object) => nativeRequest<T>("control", payload);
