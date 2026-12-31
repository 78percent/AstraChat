import { afterEach, describe, expect, it, vi } from 'vitest';
import { assetUrl, parseJsonSafe, resolveErrorMessage } from './http';
import { nativeErrorMessage, nativeRequest } from './accounts';
import { clearLiveCache, readLive, writeControl } from './live-data';
import { startSerialPoll } from '../production/hooks';

afterEach(() => {
  clearLiveCache();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('parseJsonSafe', () => {
  it('parses valid JSON responses', async () => {
    const response = new Response(JSON.stringify({ ok: true, count: 2 }), {
      headers: { 'Content-Type': 'application/json' },
    });
    expect(await parseJsonSafe(response)).toEqual({ ok: true, count: 2 });
  });

  it('returns null instead of throwing SyntaxError on 502 HTML bodies', async () => {
    const response = new Response('<html><body>502 Bad Gateway</body></html>', {
      status: 502,
      headers: { 'Content-Type': 'text/html' },
    });
    expect(await parseJsonSafe(response)).toBeNull();
  });

  it('returns null on empty response bodies', async () => {
    expect(await parseJsonSafe(new Response('', { status: 200 }))).toBeNull();
    expect(await parseJsonSafe(new Response(null, { status: 204 }))).toBeNull();
  });

  it('supports minimal test Response mocks that only implement json()', async () => {
    const mockResponse = {
      ok: true,
      json: async () => ({ contacts: [] }),
    } as unknown as Response;
    expect(await parseJsonSafe(mockResponse)).toEqual({ contacts: [] });
  });

  it('rethrows AbortError and TimeoutError during body reading instead of returning null', async () => {
    const aborted = {
      text: async () => { throw new DOMException('Aborted', 'AbortError'); },
    } as unknown as Response;
    const timedOut = {
      text: async () => { throw new DOMException('Timed out', 'TimeoutError'); },
    } as unknown as Response;
    await expect(parseJsonSafe(aborted)).rejects.toMatchObject({ name: 'AbortError' });
    await expect(parseJsonSafe(timedOut)).rejects.toMatchObject({ name: 'TimeoutError' });
  });
});

describe('friendly error handling', () => {
  it('maps unknown snake_case codes to a friendly Chinese fallback and warns', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const message = nativeErrorMessage('unexpected_internal_code');
    expect(message).not.toContain('unexpected_internal_code');
    expect(message).toMatch(/[\u4e00-\u9fff]/);
    expect(warn).toHaveBeenCalledTimes(1);
  });

  it('keeps localized Chinese status messages readable', () => {
    expect(nativeErrorMessage('启动未完成：请检查微信登录')).toBe('启动未完成：请检查微信登录');
  });

  it('falls back to friendly Chinese when resolveErrorMessage receives raw code or null payload', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(resolveErrorMessage(null, () => undefined, '服务暂时不可用，请稍后重试。')).toBe('服务暂时不可用，请稍后重试。');
    expect(resolveErrorMessage({ error: 'totally_new_error_code' }, () => undefined, '操作未完成，请稍后重试。')).toBe('操作未完成，请稍后重试。');
    expect(warn).toHaveBeenCalled();
  });

  it('returns friendly Chinese errors instead of SyntaxError on 502 HTML from API endpoints', async () => {
    vi.stubGlobal('window', { setTimeout, clearTimeout, dispatchEvent: vi.fn() });
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response('<html>502 Bad Gateway</html>', { status: 502 })));

    await expect(nativeRequest('accounts')).rejects.toThrow(/[\u4e00-\u9fff]/);
    await expect(writeControl({ op: 'status' })).rejects.toThrow(/[\u4e00-\u9fff]/);
    await expect(readLive('bootstrap', new AbortController().signal)).rejects.toThrow(/[\u4e00-\u9fff]/);
  });

  it('reports a timeout message on TimeoutError from nativeRequest', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new DOMException('Timed out', 'TimeoutError')));
    await expect(nativeRequest('accounts')).rejects.toThrow('超时');
  });
});

describe('assetUrl', () => {
  it('normalizes relative asset paths against base URL', () => {
    expect(assetUrl('/visual/ui-art/plana-seedling.webp', './')).toBe('./visual/ui-art/plana-seedling.webp');
    expect(assetUrl('visual/ui-art/plana-seedling.webp', '/console/')).toBe('/console/visual/ui-art/plana-seedling.webp');
    expect(assetUrl('/visual/ui-art/plana-seedling.webp', '/')).toBe('/visual/ui-art/plana-seedling.webp');
  });
});

describe('startSerialPoll', () => {
  it('waits for slow requests to finish before scheduling the next poll instead of aborting them', async () => {
    vi.useFakeTimers();
    let hidden = false;
    const listeners = new Map<string, () => void>();
    const doc = {
      get hidden() { return hidden; },
      addEventListener: (name: string, fn: () => void) => listeners.set(name, fn),
      removeEventListener: (name: string) => listeners.delete(name),
    };
    let resolveFirst!: () => void;
    let calls = 0;
    const tick = vi.fn(() => {
      calls += 1;
      if (calls === 1) return new Promise<void>(resolve => { resolveFirst = resolve; });
      return Promise.resolve();
    });

    const stop = startSerialPoll(tick, 2000, doc);
    expect(tick).toHaveBeenCalledTimes(1);

    // Advance well past 2000ms while first request is still pending: must NOT start a 2nd request
    await vi.advanceTimersByTimeAsync(6000);
    expect(tick).toHaveBeenCalledTimes(1);

    // Complete first request -> next poll runs 2000ms AFTER completion
    resolveFirst();
    await Promise.resolve();
    await vi.advanceTimersByTimeAsync(1999);
    expect(tick).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(tick).toHaveBeenCalledTimes(2);

    // Hide tab -> no polling while hidden
    hidden = true;
    await vi.advanceTimersByTimeAsync(10000);
    expect(tick).toHaveBeenCalledTimes(2);

    // Become visible again -> resumes immediately
    hidden = false;
    listeners.get('visibilitychange')?.();
    await Promise.resolve();
    expect(tick).toHaveBeenCalledTimes(3);

    stop();
  });
});
