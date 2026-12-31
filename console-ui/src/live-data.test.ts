import { afterEach, describe, expect, it, vi } from 'vitest';
import { clearLiveCache, readLive, mergeOlder, writeControl, type LiveBootstrap, type LiveDetail } from './api/live-data';
import { memoryAction } from './production/conversation';
import { settingsValues } from './production/form-values';

afterEach(() => { clearLiveCache(); vi.unstubAllGlobals(); });

describe('shared reads', () => {
  it('honors cancellation for a reader joining an existing request', async () => {
    vi.stubGlobal('window', { setTimeout, clearTimeout });
    let finish!: (value: Response) => void;
    vi.stubGlobal('fetch', () => new Promise<Response>(resolve => { finish = resolve; }));
    const first = readLive('bootstrap', new AbortController().signal);
    const controller = new AbortController();
    const second = readLive('bootstrap', controller.signal).catch(error => error.name);
    controller.abort();
    finish(new Response(JSON.stringify({ version: 1 })));
    expect(await first).toEqual({ version: 1 });
    expect(await second).toBe('AbortError');
  });

  it('honors cancellation when serving cached data', async () => {
    vi.stubGlobal('window', { setTimeout, clearTimeout });
    vi.stubGlobal('fetch', async () => new Response(JSON.stringify({ version: 1 })));
    await readLive('bootstrap', new AbortController().signal);
    const controller = new AbortController();
    controller.abort();
    await expect(readLive('bootstrap', controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  });

  it('shares navigation reads while allowing one reader to leave', async () => {
    vi.stubGlobal('window', { setTimeout, clearTimeout });
    let finish!: (value: Response) => void;
    const fetch = vi.fn(() => new Promise<Response>(resolve => { finish = resolve; }));
    vi.stubGlobal('fetch', fetch);
    const first = new AbortController(), second = new AbortController();
    const a = readLive('bootstrap', first.signal).catch(error => error.name);
    const b = readLive('bootstrap', second.signal);
    first.abort(); finish(new Response(JSON.stringify({ version: 1 })));
    expect(await a).toBe('AbortError');
    expect(await b).toEqual({ version: 1 });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('does not repopulate saved data with a read started before invalidation', async () => {
    vi.stubGlobal('window', { setTimeout, clearTimeout });
    let finish!: (value: Response) => void;
    const fetch = vi.fn().mockImplementationOnce(() => new Promise<Response>(resolve => { finish = resolve; }))
      .mockResolvedValue(new Response(JSON.stringify({ version: 2 })));
    vi.stubGlobal('fetch', fetch);
    const before = readLive('bootstrap', new AbortController().signal);
    clearLiveCache(); finish(new Response(JSON.stringify({ version: 1 })));
    await before;
    expect(await readLive('bootstrap', new AbortController().signal)).toEqual({ version: 2 });
    expect(fetch).toHaveBeenCalledTimes(2);
  });
});

const fixture = (id: string, epoch: number, sequences: number[], cursor: number | null): LiveDetail => ({
  session: { id, epoch, channel: 'native', channelLabel: '桌面微信', kind: 'group', peerLabel: '••••1234', personaId: 'fixture', activePersona: true, turnCount: 4, summaryRevision: 1, updatedAt: 1 },
  summary: 'Synthetic summary', summarySourceWatermark: 1, fetchedAt: 1, nextBefore: cursor,
  turns: sequences.map(sequence => ({ sequence, personaRevision: 'fixture', complete: true, createdAt: 1, inputs: [{ text: 'Fixture', displayName: 'Tester' }], replies: [] })),
});
describe('live conversation pagination', () => {
  it('sorts and deduplicates older pages without mutating either source', () => {
    const current = fixture('A', 1, [3, 4], 3), older = fixture('A', 1, [1, 2, 3], null);
    const merged = mergeOlder(current, older);
    expect(merged.turns.map(t => t.sequence)).toEqual([1, 2, 3, 4]);
    expect(merged.nextBefore).toBeNull();
    expect(current.turns).toHaveLength(2);
    expect(older.turns).toHaveLength(3);
  });
  it('refuses records from another session', () => {
    expect(() => mergeOlder(fixture('A', 1, [3], 3), fixture('B', 1, [1], null))).toThrow();
  });
  it('refuses records from an epoch cleared during pagination', () => {
    expect(() => mergeOlder(fixture('A', 1, [3], 3), fixture('A', 2, [1], null))).toThrow();
  });
});

describe('new controls request boundary', () => {
  it('saves nested feature settings without starting a vision probe', async () => {
    const requests: unknown[] = [];
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => { requests.push(JSON.parse(String(init.body))); return new Response('{}'); });
    const bootstrap = { config: { pacing: { first_delay_min: 2, first_delay_max: 4 }, contextBudget: { recent_turns: 12 }, aggregation: { enabled: true, quiet_seconds: 7, max_seconds: 20 }, vision: { enabled: true, model: 'my-vision' } } } as unknown as LiveBootstrap;
    const profiles = { active: 'deepseek', models: { deepseek: 'deepseek-chat', kouri: 'gemini' }, kouri: { baseUrl: '', keyConfigured: false, maskedKey: '', keyRevision: '' } } as const;
    await writeControl({ op: 'settings', configVersion: 'v1', ...settingsValues(bootstrap, profiles) });
    expect(requests).toHaveLength(1);
    expect(requests[0]).toMatchObject({ op: 'settings', configVersion: 'v1', aggregation: { enabled: true, quiet_seconds: 7, max_seconds: 20 }, vision: { enabled: true, model: 'my-vision' }, pacing: { first_delay_min: 2, first_delay_max: 4 } });
  });
  it('posts entry revisions and session version when forgetting a member entry', async () => {
    let request: unknown;
    vi.stubGlobal('fetch', async (_url: string, init: RequestInit) => { request = JSON.parse(String(init.body)); return new Response('{}'); });
    const detail = fixture('opaque-session', 1, [], null);
    detail.session.version = 'v8';
    await writeControl(memoryAction(detail, { action: 'member_forget', entryId: 'opaque-entry', entryRevision: 5 }));
    expect(request).toEqual({ op: 'context', id: 'opaque-session', version: 'v8', action: 'member_forget', entryId: 'opaque-entry', entryRevision: 5 });
  });
  it('reads vision catalogs without invalidating an edited session snapshot', async () => {
    vi.stubGlobal('window', { setTimeout, clearTimeout });
    const requests: string[] = [];
    vi.stubGlobal('fetch', async (url: string) => { requests.push(url); return new Response(JSON.stringify(url === '/api/control' ? { models: ['vision'] } : { version: 1 })); });
    await readLive('bootstrap', new AbortController().signal);
    await writeControl({ op: 'vision_models', model: '' });
    await readLive('bootstrap', new AbortController().signal);
    expect(requests).toEqual(['/api/live/bootstrap', '/api/control']);
  });
});
