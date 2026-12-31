import { describe, expect, it } from 'vitest';
import { groupHistory, historyPage, memoryAction, type HistoryRow } from './production/conversation';
import { settingsValues } from './production/form-values';
import type { LiveBootstrap, LiveDetail } from './api/live-data';

const detail = {
  session: { id: 'opaque-session', version: 'v7' },
  turns: [{ sequence: 4, complete: true, createdAt: 1, inputs: [
    { text: '甲的问题', displayName: '同名', speakerKey: 'opaque-a' },
    { text: '乙的问题', displayName: '同名', speakerKey: 'opaque-b' },
    { text: '乙的补充', displayName: '新昵称', speakerKey: 'opaque-b' },
  ], replies: [{ text: '回答', deliveryStatus: 'SENT' }] }],
} as LiveDetail;

describe('speaker-aware history', () => {
  it('paginates eight cards without losing their original editing references', () => {
    const groups = Array.from({ length: 19 }, (_, i) => [{ id: String(i), sequence: i, index: 0 } as HistoryRow]);
    expect(historyPage(groups, 1).rows.map(g => g[0].sequence)).toEqual([11,12,13,14,15,16,17,18]);
    expect(historyPage(groups, 2).rows.map(g => g[0].sequence)).toEqual([3,4,5,6,7,8,9,10]);
    expect(historyPage(groups, 3).rows.map(g => g[0].sequence)).toEqual([0,1,2]);
    expect(historyPage(groups.slice(0, 8), 3).current).toBe(1);
    expect(historyPage([], 1).rows).toEqual([]);
  });
  it('keeps distinct identities separate and groups renamed consecutive messages with original refs', () => {
    const groups = groupHistory(detail);
    expect(groups.map(group => group.map(row => row.content))).toEqual([['甲的问题'], ['乙的问题', '乙的补充'], ['回答']]);
    expect(groups[1].map(({ sequence, index }) => ({ sequence, index }))).toEqual([{ sequence: 4, index: 1 }, { sequence: 4, index: 2 }]);
    expect(groups[1][0].displayName).toBe('同名');
  });
  it('uses legacy names only when stable speaker keys are absent', () => {
    const legacy = structuredClone(detail);
    legacy.turns[0].inputs = [{ text: '一', displayName: '甲' }, { text: '二', displayName: '乙' }, { text: '三', displayName: '乙' }];
    expect(groupHistory(legacy).map(group => group.length)).toEqual([1, 2, 1]);
    expect(groupHistory(null)).toEqual([]);
  });
});

describe('console settings values', () => {
  const data = { config: { pacing: { first_delay_min: 2, first_delay_max: 4, unsupported: true }, contextBudget: { recent_turns: 12 } } } as unknown as LiveBootstrap;
  const profiles = { active: 'deepseek', models: { deepseek: 'deepseek-chat', kouri: 'gemini' }, kouri: { baseUrl: '', keyConfigured: false, maskedKey: '', keyRevision: '' } } as const;
  it('preserves old first-reply waits while supplying disabled opt-in defaults', () => {
    const values = settingsValues(data, profiles);
    expect(values.aggregation).toEqual({ enabled: false, quiet_seconds: 7, max_seconds: 20 });
    expect(values.vision).toEqual({ enabled: false, model: '' });
    expect(values.pacing).toEqual({ first_delay_min: 2, first_delay_max: 4 });
  });
  it('loads the saved aggregation and vision values without probing a model', () => {
    const configured = structuredClone(data);
    configured.config.aggregation = { enabled: true, quiet_seconds: 3, max_seconds: 15 };
    configured.config.vision = { enabled: true, model: 'vision-model' };
    const values = settingsValues(configured, profiles);
    expect(values.aggregation).toEqual({ enabled: true, quiet_seconds: 3, max_seconds: 15 });
    expect(values.vision).toEqual({ enabled: true, model: 'vision-model' });
  });
});

describe('member memory mutation boundary', () => {
  it('includes session concurrency guards and keeps owner identities out of entry operations', () => {
    expect(memoryAction(detail, { action: 'member_edit', entryId: 'entry-a', text: '修正', entryRevision: 2 })).toEqual({ op: 'context', id: 'opaque-session', version: 'v7', action: 'member_edit', entryId: 'entry-a', text: '修正', entryRevision: 2 });
    expect(memoryAction(detail, { action: 'member_settings', enabled: true, interval: 25, expectedRevision: 3 })).toEqual({ op: 'context', id: 'opaque-session', version: 'v7', action: 'member_settings', enabled: true, interval: 25, expectedRevision: 3 });
  });
});
