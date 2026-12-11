// Run with Playwright on NODE_PATH and an isolated Vite server at ASTRACHAT_TEST_URL.
// Every /api request is mocked: this never contacts a running chatbot.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');

async function check() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1080 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    const session = { id: 'opaque-session', version: 'v1', epoch: 0, channel: 'wechat', channelLabel: '微信', kind: 'group', peerLabel: '测试群', personaId: 'test', activePersona: true, turnCount: 1, summaryRevision: 0, updatedAt: 1 };
    const bootstrap = { schemaVersion: 1, readOnly: false, fetchedAt: 1, configVersion: 'c1', persona: { id: 'test', name: '测试角色', revision: 'p1', prompt: '测试', format: 'json', examples: [] }, config: {
      modelProfiles: { active: 'deepseek', models: { deepseek: 'deepseek-chat', kouri: 'gemini' }, kouri: { baseUrl: 'https://example.test', keyConfigured: true, maskedKey: '***', keyRevision: 'k1' } }, model: 'deepseek-chat', mode: 'neutral', providerId: 'fixture', providerEnabled: true, channels: { native: true }, onlineLookupEnabled: false, nativeReplyProbability: 1,
      pacing: { first_delay_min: 2, first_delay_max: 4, interval_min: 1, interval_max: 2, max_bubbles: 4, max_characters: 125, cooldown_seconds: 0, window_seconds: 60, max_rounds: 5 }, contextBudget: { recent_turns: 12 }, aggregation: { enabled: false, quiet_seconds: 7, max_seconds: 20 }, vision: { enabled: false, model: '' },
    }, sessions: [session], sources: [] };
    const detail = { session, summary: '手工核心记忆', summarySourceWatermark: 0, nextBefore: null, fetchedAt: 1, turns: [{ sequence: 1, complete: true, personaRevision: 'p1', createdAt: 1, inputs: [
      { text: '甲的问题', displayName: '同名', speakerKey: 'opaque-a' }, { text: '乙的问题', displayName: '同名', speakerKey: 'opaque-b' }, { text: '乙补充', displayName: '同名', speakerKey: 'opaque-b' },
    ], replies: [{ text: '测试回答', deliveryStatus: 'SENT' }] }], memberMemory: { settings: { enabled: false, interval: 20, revision: 0, last_error: '' }, entries: [
      { id: 'group-entry', ownerId: '', ownerLabel: '群核心记忆', content: '群约定', kind: 'fact', revision: 1 }, { id: 'member-entry', ownerId: 'opaque-a', ownerLabel: '小明', content: '喜欢苹果', kind: 'preference', revision: 2 },
    ] } };
    const requests = [];
    await page.route('**/api/**', async route => {
      const url = new URL(route.request().url());
      let result = {};
      if (url.pathname === '/api/live/bootstrap') result = bootstrap;
      else if (url.pathname === '/api/live/session') result = detail;
      else if (url.pathname === '/api/offline') result = { available: false, online: true, pending: 0, error: '', busy: false };
      else if (url.pathname === '/api/control') {
        const payload = route.request().postDataJSON(); requests.push(payload);
        if (payload.op === 'settings') { Object.assign(bootstrap.config, { aggregation: payload.aggregation, vision: payload.vision }); bootstrap.configVersion = 'c2'; }
        else if (payload.op === 'vision_models') result = { models: ['test-vision'], capabilityVerified: false };
        else if (payload.op === 'vision_test') result = { ok: true };
        else if (payload.op === 'features') result = { revision: 0, personaId: 'test', entries: [], schedulerEnabled: false, running: false, deliveryReady: false, timezone: 'Asia/Shanghai', targets: [], tasks: [], runs: [] };
        else if (payload.op === 'context') {
          session.version = `v${Number(session.version.slice(1)) + 1}`;
          if (payload.action === 'member_settings') Object.assign(detail.memberMemory.settings, { enabled: payload.enabled, interval: payload.interval, revision: 1 });
          if (payload.action === 'member_edit') { detail.memberMemory.entries[1].content = payload.text; detail.memberMemory.entries[1].revision++; }
          if (payload.action === 'member_forget') detail.memberMemory.entries = detail.memberMemory.entries.filter(entry => entry.id !== payload.entryId);
        }
      }
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(result) });
    });
    const output = path.resolve(__dirname, '../../.superpowers/sdd/2026-11-03-group-memory-aggregation-vision');
    const screenshot = async name => { await page.locator('.ant-message-notice').first().waitFor({ state: 'hidden' }); return page.screenshot({ path: path.join(output, name), fullPage: true }); };
    await page.goto(`${process.env.ASTRACHAT_TEST_URL || 'http://127.0.0.1:5189'}/#/model-settings`);
    await page.getByLabel('每条消息等待（秒）').waitFor();
    assert.equal(await page.getByLabel('每条消息等待（秒）').inputValue(), '7');
    assert.equal(await page.getByLabel('每条消息等待（秒）').isDisabled(), true);
    await page.getByRole('switch', { name: '启用消息聚合' }).click();
    assert.equal(await page.getByLabel('首条最短等待（秒）').isDisabled(), true);
    await page.getByLabel('最长聚合等待（秒）').fill('6');
    await page.getByRole('button', { name: '保存等待时间', exact: true }).click();
    await page.getByText('最长等待不能小于每条消息等待', { exact: true }).waitFor();
    assert.equal(requests.filter(payload => payload.op === 'settings').length, 0);
    await page.getByLabel('最长聚合等待（秒）').fill('20');
    await page.getByLabel('识图模型 ID', { exact: true }).fill('test-vision');
    await page.getByRole('switch', { name: '启用识图功能' }).click();
    await page.getByRole('button', { name: '保存等待时间', exact: true }).click();
    await page.getByText('设置已保存', { exact: true }).waitFor();
    const saved = requests.find(payload => payload.op === 'settings');
    assert.deepEqual(saved.aggregation, { enabled: true, quiet_seconds: 7, max_seconds: 20 });
    assert.deepEqual(saved.vision, { enabled: true, model: 'test-vision' });
    assert.equal(saved.pacing.first_delay_min, 2);
    assert.equal(requests.filter(payload => payload.op === 'vision_test').length, 0);
    await page.getByRole('button', { name: '测试识图', exact: true }).click();
    await page.getByText('测试通过', { exact: true }).waitFor();
    assert.equal(requests.filter(payload => payload.op === 'vision_test').length, 1);
    await screenshot('frontend-settings-dark.png');
    await page.evaluate(() => { location.hash = '/memory'; });
    await page.getByLabel('总结间隔（轮）').waitFor();
    assert.equal(await page.getByLabel('总结间隔（轮）').inputValue(), '20');
    await page.getByRole('switch', { name: '自动总结', exact: true }).click();
    await page.getByLabel('总结间隔（轮）').fill('25');
    await page.getByRole('button', { name: '保存总结设置', exact: true }).click();
    await page.waitForFunction(() => [...document.querySelectorAll('button')].some(button => button.textContent === '保存总结设置' && button.disabled && !button.classList.contains('ant-btn-loading')));
    assert.deepEqual(requests.find(payload => payload.action === 'member_settings'), { op: 'context', id: 'opaque-session', version: 'v1', action: 'member_settings', enabled: true, interval: 25, expectedRevision: 0 });
    const selectMember = async () => {
      const combo = page.getByRole('combobox', { name: '选择记忆对象' });
      await combo.focus(); await combo.press('ArrowDown');
      await page.locator('.ant-select-dropdown:visible').getByTitle('小明', { exact: true }).click();
      await combo.press('Escape');
    };
    await selectMember();
    const entry = page.locator('.memory-entry').filter({ hasText: '喜欢苹果' });
    await entry.getByRole('button', { name: /^编\s*辑$/ }).click();
    await page.getByLabel('记忆条目内容').fill('喜欢梨');
    await page.getByRole('button', { name: '保存条目', exact: true }).click();
    await page.getByText('群约定', { exact: true }).waitFor();
    const edit = requests.find(payload => payload.action === 'member_edit');
    assert.equal(edit.entryId, 'member-entry'); assert.equal(edit.entryRevision, 2); assert.equal(edit.text, '喜欢梨'); assert.equal('ownerId' in edit, false);
    await selectMember(); await page.getByText('喜欢梨', { exact: true }).waitFor();
    await screenshot('frontend-memory-dark.png');
    await page.getByRole('button', { name: /^忘\s*记$/ }).click();
    await page.getByRole('dialog').getByRole('button', { name: /^忘\s*记$/ }).click();
    await page.getByText('群约定', { exact: true }).waitFor();
    assert.equal(requests.find(payload => payload.action === 'member_forget').entryRevision, 3);
    await page.evaluate(() => { location.hash = '/context'; });
    await page.locator('.message-card').first().waitFor();
    assert.equal(await page.locator('.message-card').count(), 3);
    assert.ok((await page.locator('.message-card').nth(1).innerText()).includes('乙补充'));
    await screenshot('frontend-context-dark.png');
    await page.setViewportSize({ width: 390, height: 844 }); await screenshot('frontend-context-mobile.png');
    assert.deepEqual(errors, []);
    console.log('PASS: aggregation validation/save; no automatic vision probe; explicit vision test; summary settings; member edit/forget; speaker grouping; no page errors.');
  } finally { await browser.close(); }
}
check().catch(error => { console.error(error); process.exit(1); });
