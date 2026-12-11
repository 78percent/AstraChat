import type { LiveDetail } from "../../api/live-data";

// Explicit preview only. Same DTOs as the real console; no API calls or storage writes.
export function createContextDemo(): LiveDetail[] {
  const make = (
    id: string,
    kind: "group" | "private",
    peerLabel: string,
  ): LiveDetail => ({
    session: {
      id,
      kind,
      peerLabel,
      channel: "native",
      channelLabel: "微信",
      personaId: "demo",
      activePersona: true,
      epoch: 0,
      turnCount: 13,
      summaryRevision: 0,
      updatedAt: 1793692800,
      version: "demo-0",
    },
    summary:
      kind === "group"
        ? "周末小分队喜欢轻松的近郊出行。讨论安排时，先确定时间，再一起决定路线。"
        : "和小林聊天时，先给简明建议，需要时再展开细节。",
    summarySourceWatermark: 0,
    fetchedAt: 1793692800,
    nextBefore: null,
    turns: Array.from({ length: 13 }, (_, i) => ({
      sequence: i + 1,
      personaRevision: "demo",
      complete: true,
      createdAt: 1793689200 + i * 180,
      inputs: [
        {
          text: [
            "周六想找个安静一点的地方走走，有什么建议吗？",
            "我比较喜欢有树荫的路线，不想走太远。",
            "那我们上午出发吧，下午还能留点时间喝咖啡。",
            "吃饭的地方能不能选一家不太辣的？小林最近想吃清淡一点。",
            "这个安排不错，能帮我们把时间和需要带的东西整理一下吗？",
          ][i % 5],
          displayName: kind === "private" || i % 2 === 0 ? "小林" : "阿泽",
          speakerKey:
            kind === "private" || i % 2 === 0 ? "demo-lin" : "demo-ze",
        },
      ],
      replies: [
        {
          text: [
            "可以考虑湖边步道。路程不长，树荫也多，走累了还能在附近坐一会儿。",
            "好，那就把路线控制在两公里左右。我们慢慢走，不用赶时间。",
            "九点半集合怎么样？先沿湖走一段，中午吃饭，下午再去咖啡店。",
            "我记住啦。选清淡菜比较多的餐厅，点菜时也可以提醒少放辣椒。",
            "上午九点半集合，带水、防晒和一件薄外套。中午就近吃饭，下午的咖啡时间留得宽松一些。",
          ][i % 5],
          deliveryStatus: "SENT",
        },
      ],
    })),
    memberMemory: {
      settings: { enabled: true, interval: 20, revision: 1 },
      entries: [
        {
          id: `${id}-shared`,
          ownerId: "",
          ownerLabel: "群共同记忆",
          kind: "fact",
          content:
            kind === "group"
              ? "周末活动优先选择交通方便、步行距离适中的路线。"
              : "约好下次聊一聊最近读的书。",
          revision: 1,
        },
        {
          id: `${id}-lin`,
          ownerId: "demo-lin",
          ownerLabel: "小林",
          kind: "preference",
          content: "喜欢清淡口味，不太能吃辣；出游时偏爱安静、有树荫的地方。",
          revision: 1,
        },
        ...(kind === "group"
          ? [
              {
                id: `${id}-ze`,
                ownerId: "demo-ze",
                ownerLabel: "阿泽",
                kind: "impression",
                content:
                  "喜欢提前确认时间安排，讨论活动时会主动照顾其他人的偏好。",
                revision: 1,
              },
            ]
          : []),
      ],
    },
  });
  return [
    make("demo-group-weekend", "group", "周末小分队"),
    make("demo-group-reading", "group", "晚间读书会"),
    make("demo-private-lin", "private", "小林"),
  ];
}

export function updateContextDemo(
  data: LiveDetail[],
  id: string,
  payload: object,
): LiveDetail[] {
  const next = structuredClone(data);
  const detail = next.find((d) => d.session.id === id);
  if (!detail) return next;
  const change = payload as {
    action: string;
    text?: string;
    entryId?: string;
    role?: "user" | "assistant";
    messages?: { sequence: number; index: number }[];
  };
  const entries = detail.memberMemory!.entries;
  if (change.action === "summary") detail.summary = change.text || "";
  if (change.action === "member_forget")
    detail.memberMemory!.entries = entries.filter(
      (e) => e.id !== change.entryId,
    );
  if (change.action === "member_edit") {
    const entry = entries.find((e) => e.id === change.entryId);
    if (entry) {
      entry.content = change.text || "";
      entry.revision++;
    }
  }
  if (change.action === "clear") {
    detail.turns = [];
    detail.summary = "";
    detail.memberMemory!.entries = [];
  }
  if (change.action === "edit_group" || change.action === "delete_group") {
    const refs = change.messages || [];
    for (const ref of [...refs].reverse()) {
      const turn = detail.turns.find((t) => t.sequence === ref.sequence);
      if (!turn) continue;
      const rows = change.role === "user" ? turn.inputs : turn.replies;
      if (
        change.action === "edit_group" &&
        ref.sequence === refs[0]?.sequence &&
        ref.index === refs[0]?.index
      ) {
        rows[ref.index].text = change.text || "";
        rows[ref.index].edited = true;
      } else rows.splice(ref.index, 1);
    }
  }
  detail.session.version = `demo-${Number(detail.session.version?.split("-")[1] || 0) + 1}`;
  detail.session.turnCount = detail.turns.length;
  return next;
}
