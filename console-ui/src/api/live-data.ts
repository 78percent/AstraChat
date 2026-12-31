import { lookupNativeError } from "./accounts";
import { parseJsonSafe, resolveErrorMessage } from "./http";
import { scopedReadUrl } from "./scoped-url";

export type LiveSession = {
  id: string;
  channel: "native";
  channelLabel: string;
  kind: "private" | "group";
  peerLabel: string;
  peerId?: string;
  personaId: string;
  activePersona: boolean;
  epoch: number;
  turnCount: number;
  summaryRevision: number;
  updatedAt: number;
  version?: string;
};
type LiveTurn = {
  sequence: number;
  personaRevision: string;
  complete: boolean;
  createdAt: number;
  inputs: {
    text: string;
    displayName: string;
    speakerKey?: string;
    edited?: boolean;
  }[];
  replies: {
    text: string;
    deliveryStatus: "SENT" | "API_ACCEPTED";
    edited?: boolean;
  }[];
};
export type LiveDetail = {
  session: LiveSession;
  summary: string;
  summarySourceWatermark: number;
  turns: LiveTurn[];
  nextBefore: number | null;
  fetchedAt: number;
  backups?: { id: string; createdAt: number }[];
  memberMemory?: {
    settings: {
      enabled: boolean;
      interval: number;
      revision: number;
      last_error?: string;
    };
    entries: {
      id: string;
      ownerId: string;
      ownerLabel: string;
      content: string;
      kind: string;
      revision: number;
    }[];
  };
};
export type LiveBootstrap = {
  offline?: OfflineState;
  schemaVersion: number;
  readOnly: boolean;
  fetchedAt: number;
  configVersion: string;
  persona: {
    id: string;
    name: string;
    revision: string;
    prompt: string;
    format: string;
    examples: { role: string; content: string }[];
  };
  config: {
    modelProfiles?: ModelProfiles;
    searchModel?: string;
    searchEndpoint?: { protocol: 'kouri' | 'chat' | 'http'; url: string; params: string };
    searchCredential?: { keyConfigured: boolean; keyRevision: string };
    imageModel?: string;
    aggregation?: {
      enabled: boolean;
      quiet_seconds: number;
      max_seconds: number;
    };
    vision?: { enabled: boolean; model: string };
    mode: string;
    providerId: string;
    model: string | null;
    providerEnabled: boolean;
    channels: { native: boolean };
    onlineLookupEnabled: boolean;
    nativeReplyProbability: number | null;
    pacing: Record<string, number | boolean>;
    contextBudget: Record<string, number>;
  };
  sessions: LiveSession[];
  sources: { channel: "native"; label: string; status: "ready" | "missing" }[];
};
export type ModelProfile = "deepseek" | "kouri";
export type ModelProfiles = {
  active: ModelProfile;
  models: Record<ModelProfile, string>;
  kouri: {
    baseUrl: string;
    keyConfigured: boolean;
    maskedKey: string;
    keyRevision: string;
  };
};

const errors: Record<string, string> = {
  invalid_aggregation: "请检查聚合等待时间，最长等待不能小于每条消息等待。",
  invalid_member_settings: "学习间隔必须为正整数。",
  member_memory_unavailable: "暂时无法读取记忆条目，请刷新后重试。",
  member_entry_not_found: "这条记忆已变化，请刷新后重新选择。",
  invalid_vision_model: "请填写识图模型 ID。",
  vision_model_required: "请先填写识图模型 ID。",
  vision_test_failed: "识图测试未成功，请检查模型 ID、API 密钥或网络连接。",
  vision_unavailable: "识图服务暂未就绪。",
  offline_snapshot_missing:
    "尚未同步本机配置。首次使用请先在首页启动机器人，控制台会自动同步。",
  offline_requires_runtime: "请先启动机器人并同步已保存的配置，再执行测试或预览。",
  offline_pending:
    "配置正在同步中，或有冲突待处理；当前输入已保留，请稍后再保存。",
  offline_snapshot_stale: "本机配置尚未更新，请先连接机器人后再保存；当前输入已保留。",
  sync_uncertain: "上次保存结果未确认，已暂停自动重试，请核对最新配置。",
  active_persona_delete: "请先切换到其他角色，再删除当前使用中的角色。",
  invalid_console_model:
    "请输入有效的模型 ID；使用 DeepSeek 官方方案时，模型名须以 deepseek- 开头。",
  invalid_model_profile: "请选择 DeepSeek 或 Kouri 方案。",
  invalid_model_key: "请输入有效的 API Key，不能包含空格。",
  search_url_invalid: "请输入完整的 HTTPS 地址（本机调试可使用 HTTP），不要包含密钥或多余参数。",
  search_params_invalid: "请求参数必须是合法的 JSON 对象，密钥请填写在专用输入框中。",
  search_key_invalid: "搜索密钥长度须在 1–512 个可见英文字符之间，不能包含空格。",
  model_key_required: "请先保存所选 API 方案的密钥。",
  model_key_in_use: "请先切回 DeepSeek 方案，再更换或删除 Kouri 密钥。",
  model_key_changed_restart_required:
    "密钥配置已在外部修改，请重新连接机器人。",
  model_credentials_unavailable: "无法读取本机密钥配置，请检查配置文件权限。",
  model_provider_unavailable: "模型服务尚未就绪，请先在首页启动机器人。",
  model_auth_failed: "API Key 验证失败，请检查密钥是否正确或已过期。",
  model_access_denied: "接口拒绝访问，请检查 API 密钥权限或账号状态。",
  model_rate_limited: "接口请求频率受限或额度不足，请检查账户余额后重试。",
  model_parameters_rejected: "接口不接受当前参数或模型 ID，已保持原方案不变。",
  model_test_timeout: "模型连接测试超时，已保持原方案不变。",
  model_response_invalid: "模型返回格式不符合要求，已保持原方案不变。",
  model_test_failed: "模型调用未成功，请检查接口配置或网络；当前方案保持不变。",
  invalid_persona: "角色列表已变化，请刷新后重试。",
  invalid_worldbook: "世界书条目内容不能为空，最多保存 20 条。",
  invalid_worldbook_keywords: "请填写至少一个触发关键词，多个词用逗号分隔。",
  worldbook_budget_exceeded:
    "已启用的世界书内容过长（超出 3,000 Token 限制），请精简内容或关闭部分条目。",
  feature_service_unavailable: "世界书和定时任务服务暂未就绪，请确认机器人已连接。",
  invalid_schedule:
    "请检查任务内容和发送对象；固定文字最多 125 字，生成要求最多 800 字。",
  invalid_schedule_time: "请选择有效的执行时间。",
  schedule_time_in_past: "请选择至少 5 秒后的时间，再启用任务。",
  schedule_target_unavailable: "该接收对象不在已允许的微信联系人中。",
  schedule_service_unavailable: "机器人服务未就绪，请在首页检查连接状态。",
  schedule_generated_text_invalid:
    "生成的消息为空或超过 125 字，请调整要求后重试。",
  schedule_busy: "这条任务正在执行中，请稍后再修改。",
  too_many_schedules: "定时任务数量已达 100 项上限。",
  revision_conflict: "数据已被其他操作更新，本次未覆盖；请刷新后重新编辑。",
  management_unavailable: "机器人控制服务尚未就绪，请先在首页启动机器人。",
  management_failed: "操作未确认完成，请刷新状态后重试。",
  summary_budget_exceeded: "核心记忆过长，请精简后再保存。",
  fixed_context_budget_exceeded: "角色描述过长，请精简后再保存。",
  persona_budget_exceeded: "角色描述过长，请精简后再保存。",
  invalid_context_text: "请输入非空内容，最多 10,000 字。",
  incompatible_pacing_deadlines:
    "等待时间与气泡数设置过长，超出了回复时限，请调短等待时间或减少气泡数。",
  model_not_available: "当前账号无法使用该模型，请重新读取可用模型列表。",
  native_reply_limit: "微信桌面端单次最多发送 4 条气泡、合计不超过 125 字。",
  runtime_unavailable:
    "暂时无法连接机器人服务，请先在首页确认机器人和 Docker 正在运行。",
  persona_revision_mismatch: "角色文件版本不一致，已停止读取，请刷新重试。",
  session_changed: "该会话已更新或清空，请刷新后查看。",
  session_not_found: "该会话已不存在，请刷新会话列表。",
  invalid_memory_record: "对话记录格式异常，暂未显示该会话。",
  unsupported_memory_schema: "当前聊天记录数据版本暂不支持读取，请更新控制台后重试。",
  local_origin_required: "请在本机打开控制台地址后再执行此操作。",
  reader_busy: "正在读取数据，请稍后重试。",
};

const lookupLiveError = (code: string): string | undefined => errors[code] ?? lookupNativeError(code);

export async function writeControl<T = Record<string, unknown>>(
  payload: object,
  endpoint = "control",
  accountId: string | null = null,
): Promise<T> {
  let response: Response;
  let data: Record<string, unknown> | null;
  try {
    response = await fetch(accountId ? `/api/native/accounts/${encodeURIComponent(accountId)}/${endpoint}` : `/api/${endpoint}`, {
      method: "POST",
      cache: "no-store",
      credentials: "omit",
      headers: {
        "X-Console-Read": "1",
        "X-Console-Write": "1",
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(60000),
    });
    data = await parseJsonSafe<Record<string, unknown>>(response);
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    if (error instanceof DOMException && error.name === "TimeoutError") {
      throw new Error("请求超时，请检查机器人运行状态后重试。");
    }
    throw new Error("无法连接本地控制台服务，请确认启动器正在运行。");
  }
  if (!response.ok) {
    throw new Error(resolveErrorMessage(data, lookupLiveError, "操作失败，请检查输入或刷新后重试。"));
  }
  if (!data) {
    throw new Error("本地控制台返回了异常响应，请刷新重试。");
  }
  const op = payload as { op?: string; action?: string };
  const readOnly =
    [
      "status",
      "personas",
      "persona_read",
      "models",
      "vision_models",
      "vision_test",
    ].includes(op.op || "") ||
    (op.op === "features" && (!op.action || op.action === "get"));
  if (endpoint === "control" && !readOnly) clearLiveCache();
  if (data.offline && typeof window !== "undefined") {
    window.dispatchEvent(
      new CustomEvent("console-offline-status", { detail: { ...(data.offline as object), accountId } }),
    );
  }
  return data as T;
}

export type OfflineState = {
  available: boolean;
  online: boolean;
  pending: number;
  error: string;
  syncedAt?: number;
  generation?: string;
  busy: boolean;
  runtimeNeedsRestart?: boolean;
};

const liveCache = new Map<string, { at: number; value: unknown }>();
const liveRequests = new Map<string, Promise<unknown>>();
let cacheEpoch = 0;

export function clearLiveCache() {
  cacheEpoch++;
  liveCache.clear();
  liveRequests.clear();
}

export async function readLive<T>(
  path: string,
  signal: AbortSignal,
  accountId: string | null = null,
): Promise<T> {
  if (signal.aborted) throw new DOMException("Aborted", "AbortError");
  const cacheKey = `${accountId || "legacy"}:${path}`;
  const cached = liveCache.get(cacheKey);
  if (cached && Date.now() - cached.at < 3000) return cached.value as T;
  let request = liveRequests.get(cacheKey) as Promise<T> | undefined;
  if (!request) {
    const epoch = cacheEpoch;
    request = fetchLive<T>(path, accountId)
      .then((value) => {
        if (epoch === cacheEpoch)
          liveCache.set(cacheKey, { at: Date.now(), value });
        return value;
      })
      .finally(() => {
        if (liveRequests.get(cacheKey) === request) liveRequests.delete(cacheKey);
      });
    liveRequests.set(cacheKey, request);
  }
  const value = await request;
  if (signal.aborted) throw new DOMException("Aborted", "AbortError");
  return value;
}

async function fetchLive<T>(path: string, accountId: string | null): Promise<T> {
  const timeout = new AbortController();
  const timer = window.setTimeout(() => timeout.abort(), 16000);
  try {
    const response = await fetch(scopedReadUrl(`/api/live/${path}`, accountId), {
      headers: { "X-Console-Read": "1" },
      cache: "no-store",
      credentials: "omit",
      signal: timeout.signal,
    });
    const payload = await parseJsonSafe<Record<string, unknown>>(response);
    if (!response.ok) {
      throw new Error(resolveErrorMessage(payload, lookupLiveError, "暂时无法读取数据，请刷新重试。"));
    }
    if (!payload) {
      throw new Error("本地数据接口返回了异常内容，请刷新重试。");
    }
    return payload as T;
  } catch (error) {
    if (timeout.signal.aborted) throw new Error("读取超时，请刷新重试。");
    if (error instanceof TypeError || error instanceof SyntaxError)
      throw new Error("无法连接本地数据接口，请使用启动器打开控制台。");
    throw error;
  } finally {
    window.clearTimeout(timer);
  }
}

export function sessionKey(session: LiveSession) {
  return `${session.id}:${session.epoch}`;
}

export function mergeOlder(current: LiveDetail, older: LiveDetail): LiveDetail {
  if (sessionKey(current.session) !== sessionKey(older.session))
    throw new Error("会话已变化，请刷新。");
  const turns = new Map(
    [...older.turns, ...current.turns].map((turn) => [turn.sequence, turn]),
  );
  return {
    ...current,
    turns: [...turns.values()].sort((a, b) => a.sequence - b.sequence),
    nextBefore: older.nextBefore,
  };
}
