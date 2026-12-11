import { describe, expect, it } from "vitest";
import { contactKey, directoryContacts, resolveRoute, routeHash, sessionForContact, worldbookRequest, clearRequest, runtimeView, resultNotice, RequestScope } from "./model";
import type { LiveDetail, LiveSession } from "../api/live-data";

const session = (values: Partial<LiveSession> = {}): LiveSession => ({ id: "s", channel: "native", channelLabel: "微信", kind: "private", peerLabel: "Friend", peerId: "peer", personaId: "p", activePersona: true, epoch: 1, turnCount: 2, summaryRevision: 3, updatedAt: 1, version: "v1", ...values });
const contact = { id: "c", peerId: "peer", kind: "private" as const, name: "Friend", enabled: false };

describe("production routing and scope", () => {
  it("defaults to legacy home without forcing account registration", () => {
    expect(resolveRoute("")).toEqual({ page: "home", accountId: null, peerId: null, kind: null });
    expect(resolveRoute("#/memory").accountId).toBeNull();
  });
  it("keeps old links and account IDs while normalizing pages", () => {
    expect(resolveRoute("#/model-settings?accountId=a%2Fb").page).toBe("settings");
    expect(resolveRoute("#/reminders").page).toBe("schedules");
    expect(resolveRoute(routeHash("memory", "a/b", contact))).toEqual({ page: "memory", accountId: "a/b", peerId: "peer", kind: "private" });
  });
  it("does not mix equal peer IDs in different conversation kinds", () => {
    expect(contactKey(contact)).not.toBe(contactKey({ ...contact, kind: "group" }));
    expect(sessionForContact([session({ kind: "group" }), session({ id: "correct" })], contact, "p")?.id).toBe("correct");
    expect(sessionForContact([session({ personaId: "old", activePersona: false })], contact, "p")).toBeUndefined();
  });
  it("keeps history reachable without inventing enabled registered contacts", () => {
    const rows = directoryContacts([], [session()]);
    expect(rows[0]).toMatchObject({ peerId: "peer", registered: false, enabled: false });
    expect(directoryContacts([contact], [session()])).toHaveLength(1);
  });
  it("invalidates stale reads and writes on scope change or newer request", () => {
    const scope = new RequestScope(); const old = scope.begin(); const current = scope.begin();
    expect(scope.current(old)).toBe(false); expect(scope.current(current)).toBe(true);
    scope.invalidate(); expect(scope.current(current)).toBe(false);
  });
});
describe("real business payloads", () => {
  it("binds worldbook read/save to conversation AND persona with version", () => {
    expect(worldbookRequest(contact, "p", 7, [])).toEqual({ op: "features", action: "worldbook", scope: { channel: "native", kind: "private", peerId: "peer" }, personaId: "p", revision: 7, entries: [] });
    expect(worldbookRequest(contact, "p")).toEqual({ op: "features", scope: { channel: "native", kind: "private", peerId: "peer" }, personaId: "p" });
  });
  it("sends an explicit backup flag only for clear", () => {
    const detail = { session: session() } as LiveDetail;
    expect(clearRequest(detail, false)).toMatchObject({ op: "context", id: "s", version: "v1", action: "clear", backup: false });
    expect(clearRequest(detail, true).backup).toBe(true);
  });
  it("reports offline queued writes instead of claiming runtime applied", () => {
    expect(resultNotice({ offline: { online: false, pending: 2 } })).toContain("待同步");
    expect(resultNotice({ applicationState: "applying" })).toContain("应用中");
    expect(resultNotice({ applicationState: "failed" })).not.toBe("已保存");
  });
});
describe("runtime truth", () => {
  it("never promotes launcher active/starting to ready", () => {
    expect(runtimeView(null, { stage: "starting", active: true, connected: false, canStart: false, canReconnect: false, message: "等待 Docker" }).ready).toBe(false);
    expect(runtimeView(null, null).label).toBe("状态未知");
  });
  it("does not show another managed account as selected-account ready", () => {
    const runtime = { account_id: "other", state: "running", connection_state: "connected", login_state: "logged_in" };
    expect(runtimeView("selected", null, runtime).ready).toBe(false);
    expect(runtimeView("other", null, runtime).ready).toBe(true);
    expect(runtimeView("other", null, {...runtime, connection_state: "disconnected"}).ready).toBe(false);
    expect(runtimeView("other", null, {...runtime, connection_state: "ready"}).ready).toBe(false);
  });
});
