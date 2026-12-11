import { afterEach, describe, expect, it, vi } from "vitest";
import { readContacts, writeContact } from "./contacts";
afterEach(()=>vi.unstubAllGlobals());
describe("real shared contact API",()=>{
 it("omits accountId for legacy reads and writes",async()=>{
  const fetcher=vi.fn().mockResolvedValue({ok:true,json:async()=>({contacts:[],discovered:[]})}); vi.stubGlobal("fetch",fetcher);
  await readContacts(null,new AbortController().signal); await writeContact(null,{op:"register",peerId:"p",kind:"private",name:"Friend",enabled:false});
  expect(fetcher.mock.calls[0][0]).toBe("/api/console/contacts"); expect(JSON.parse(fetcher.mock.calls[1][1].body)).not.toHaveProperty("accountId");
  expect(fetcher.mock.calls[1][1].headers["X-Console-Write"]).toBe("1");
 });
 it("binds managed reads and permission writes to the captured account",async()=>{
  const fetcher=vi.fn().mockResolvedValue({ok:true,json:async()=>({contacts:[],discovered:[]})}); vi.stubGlobal("fetch",fetcher);
  await readContacts("a/b",new AbortController().signal); await writeContact("a/b",{op:"update",peerId:"group@chatroom",kind:"group",enabled:true});
  expect(fetcher.mock.calls[0][0]).toContain("accountId=a%2Fb"); expect(JSON.parse(fetcher.mock.calls[1][1].body)).toMatchObject({accountId:"a/b",enabled:true});
 });
 it("rejects failed responses rather than returning optimistic contact data",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue({ok:false,json:async()=>({error:"revision_conflict",message:"Conflict"})}));
  await expect(writeContact(null,{op:"remove",peerId:"p",kind:"private"})).rejects.toThrow();
 });
});
