const RAW_CODE_RE = /^[a-z0-9_.:-]+$/i;

export function isRawErrorCode(value: string): boolean {
  const trimmed = value.trim();
  return trimmed.length > 0 && RAW_CODE_RE.test(trimmed);
}

export async function parseJsonSafe<T = Record<string, unknown>>(response: Response): Promise<T | null> {
  try {
    if (typeof response.text === 'function') {
      const text = await response.text();
      if (!text.trim()) return null;
      return JSON.parse(text) as T;
    }
    if (typeof response.json === 'function') {
      return (await response.json()) as T;
    }
    return null;
  } catch (error) {
    if (error instanceof DOMException && (error.name === 'AbortError' || error.name === 'TimeoutError')) {
      throw error;
    }
    return null;
  }
}

export function resolveErrorMessage(
  payload: Record<string, unknown> | null | undefined,
  lookup: (code: string) => string | undefined,
  fallback: string,
): string {
  const errorCode = typeof payload?.error === 'string' ? payload.error.trim() : '';
  const reasonCode = typeof payload?.reason === 'string' ? payload.reason.trim() : '';
  const messageText = typeof payload?.message === 'string' ? payload.message.trim() : '';

  if (errorCode) {
    const mapped = lookup(errorCode);
    if (mapped) return mapped;
  }
  if (reasonCode) {
    const mapped = lookup(reasonCode);
    if (mapped) return mapped;
  }
  if (messageText) {
    const mapped = lookup(messageText);
    if (mapped) return mapped;
    if (!isRawErrorCode(messageText)) return messageText;
  }
  const raw = errorCode || reasonCode || messageText;
  if (raw) {
    console.warn('[AstraChat] Unmapped API error:', raw);
  }
  return fallback;
}

export function assetUrl(path: string, base: string = import.meta.env.BASE_URL || './'): string {
  const normalizedBase = base.endsWith('/') ? base : `${base}/`;
  const normalizedPath = path.replace(/^\/+/, '');
  return `${normalizedBase}${normalizedPath}`;
}
