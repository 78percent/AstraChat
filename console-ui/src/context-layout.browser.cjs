// Isolated browser acceptance: the explicit preview only mutates in-memory fixtures.
const { chromium } = require('playwright');
const assert = require('node:assert/strict');
const path = require('node:path');

(async () => {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
    const errors = [], writes = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/api/**', route => {
      if (route.request().method() !== 'GET') writes.push(route.request().url());
      return route.fulfill({ json: { available: true, online: false, pending: 0, error: '', busy: false } });
    });
    const select = async (name, label) => {
      const input = page.getByRole('combobox', { name, exact: true });
      await input.focus(); await input.press('ArrowDown');
      await page.locator('.ant-select-dropdown:visible').getByTitle(label, { exact: true }).click();
      await input.press('Escape');
    };
    const screenshot = async name => {
      await page.locator('.context-preview-bar').click();
      await page.waitForTimeout(300); // Allow the tab/Select transitions to settle for visual inspection.
      return page.screenshot({ path: path.resolve('.superpowers/sdd/2026-11-03-context-layout', name), fullPage: true });
    };
    await page.goto(process.env.ASTRACHAT_TEST_URL || 'http://127.0.0.1:5189/?preview=context#/context');
    await page.locator('.message-card').first().waitFor();
    assert.equal(await page.locator('.message-card').count(), 8);
    const widthRatio = await page.locator('.context-layout').evaluate(el => el.querySelector('.context-history-card').getBoundingClientRect().width / el.getBoundingClientRect().width);
    assert.ok(Math.abs(widthRatio - .6) < .002, `history width must be 60%: ${widthRatio}`);
    assert.equal(await page.getByRole('switch', { name: '清空前备份' }).getAttribute('aria-checked'), 'true');
    assert.equal(await page.getByText('备份当前上下文', { exact: true }).count(), 0);
    const offset = await page.locator('.message-card').first().evaluate(el => {
      const a = el.getBoundingClientRect(), b = el.querySelector('.message-footer').getBoundingClientRect();
      return Math.abs(a.y + a.height / 2 - b.y - b.height / 2);
    });
    assert.ok(offset < 2, `actions must be vertically centered: ${offset}`);
    await screenshot('context-history-desktop.png');
    await page.locator('.ant-pagination-item-2').click();
    assert.equal(await page.locator('.message-card').count(), 8);
    const firstId = await page.locator('.message-card').first().getByRole('button', { name: /^编辑消息 / }).getAttribute('aria-label');
    await page.locator('.message-card').first().getByRole('button', { name: /^编辑消息 / }).click();
    await page.getByLabel('上下文内容').fill('分页编辑后的示例内容');
    await page.getByRole('dialog').getByRole('button', { name: '保存到机器人' }).click();
    await page.locator('.message-content').getByText('分页编辑后的示例内容', { exact: true }).waitFor();
    assert.equal(await page.locator('.message-card').first().getByRole('button', { name: /^编辑消息 / }).getAttribute('aria-label'), firstId);
    await page.locator('.ant-pagination-item-4').click();
    assert.equal(await page.locator('.message-card').count(), 2);
    await page.getByRole('tab', { name: '长期记忆', exact: true }).click();
    await select('选择群成员', '小林');
    await page.getByText('小林的长期记忆', { exact: true }).waitFor();
    await screenshot('context-memory-desktop.png');
    const entry = page.locator('.memory-entry');
    assert.equal(await entry.count(), 1);
    await entry.getByRole('button', { name: /^编\s*辑$/ }).click();
    await page.getByLabel('记忆条目内容').fill('喜欢清淡口味，也喜欢徒步。');
    await page.getByRole('button', { name: '保存条目' }).click();
    await page.locator('.memory-entry').getByText('喜欢清淡口味，也喜欢徒步。', { exact: true }).waitFor();
    await select('会话类型', '私聊');
    assert.equal(await page.getByRole('combobox', { name: '选择群成员' }).count(), 0);
    await page.getByText('私聊长期记忆', { exact: true }).waitFor();
    assert.equal(await page.locator('.memory-entry').count(), 2);
    await select('会话类型', '群聊');
    await select('选择群成员', '小林');
    await page.getByText('喜欢清淡口味，也喜欢徒步。', { exact: true }).waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    await screenshot('context-memory-mobile.png');
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.getByRole('tab', { name: '对话历史', exact: true }).click();
    await screenshot('context-history-mobile.png');
    assert.equal(await page.locator('.message-card').count(), 8);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    assert.deepEqual(writes, []);
    assert.deepEqual(errors, []);
    await page.setViewportSize({ width: 1440, height: 1100 });
    const settings = page.locator('.context-settings-card');
    await settings.getByRole('button', { name: /^清\s*空$/ }).click();
    await page.getByRole('dialog').getByRole('button', { name: /^清\s*空$/ }).click();
    await page.getByText('当前会话暂无对话记录', { exact: true }).waitFor();
    await settings.getByRole('button', { name: /^恢\s*复$/ }).click();
    await page.getByRole('dialog').getByRole('button', { name: /^恢\s*复$/ }).click();
    await page.locator('.message-card').first().waitFor();
    await page.getByRole('switch', { name: '清空前备份' }).click();
    await page.locator('.context-refresh').click();
    await settings.getByRole('button', { name: /^清\s*空$/ }).click();
    await page.getByRole('dialog').getByText('本次不创建备份。').waitFor();
    await page.getByRole('dialog').getByRole('button', { name: /^清\s*空$/ }).click();
    await page.getByText('当前会话暂无对话记录', { exact: true }).waitFor();
    assert.equal(await settings.getByRole('button', { name: /^恢\s*复$/ }).isDisabled(), true);
    assert.deepEqual(writes, []);
    // Normal production component with paged backend responses, independent of preview state.
    const real = await browser.newPage({ viewport: { width: 1440, height: 1100 } });
    const session = { id: 'cursor-session', kind: 'group', peerLabel: '游标测试群', channel: 'native', channelLabel: '微信', personaId: 'test', activePersona: true, epoch: 0, turnCount: 8, summaryRevision: 0, updatedAt: 1, version: 'v1' };
    const turns = start => Array.from({ length: 4 }, (_, i) => ({ sequence: start + i, createdAt: 1, complete: true, personaRevision: 'p1', inputs: [{ text: `问题${start+i}`, displayName: '甲', speakerKey: 'a' }], replies: [{ text: `回答${start+i}`, deliveryStatus: 'SENT' }] }));
    const cursors = [];
    await real.route('**/api/**', route => {
      const url = new URL(route.request().url());
      let json = { available: true, online: false, pending: 0, busy: false, error: '' };
      if (url.pathname === '/api/live/bootstrap') json = { schemaVersion: 1, fetchedAt: 1, sources: [], sessions: [session], persona: { id: 'test', name: '测试角色' }, config: {} };
      if (url.pathname === '/api/live/session') { const before = url.searchParams.get('before'); cursors.push(before); json = { session, summary: '', turns: turns(before ? 1 : 5), nextBefore: before ? null : 5, fetchedAt: 1 }; }
      return route.fulfill({ json });
    });
    await real.goto('http://127.0.0.1:5189/#/context');
    await real.locator('.message-card').first().waitFor();
    await real.locator('.ant-pagination-item-2').click();
    await real.locator('.message-content').getByText('问题1', { exact: true }).waitFor();
    assert.equal(await real.locator('.message-card').count(), 8);
    assert.deepEqual(cursors, [null, '5']);
    await real.locator('.ant-pagination-item-1').click();
    await real.locator('.message-content').getByText('问题5', { exact: true }).waitFor();
    assert.deepEqual(cursors, [null, '5']);
    await real.close();
    console.log('PASS: 8-card pagination and backend cursors, page editing refs, centered actions, group/private/member memory, isolated mock writes, desktop/mobile layout.');
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exit(1); });
