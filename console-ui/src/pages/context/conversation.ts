import type { LiveDetail } from "../../api/live-data";

export type HistoryRow = {
  id: string;
  role: "user" | "assistant";
  index: number;
  content: string;
  sequence: number;
  time: number;
  status?: string;
  complete: boolean;
  edited: boolean;
  displayName?: string;
  speakerKey?: string;
};

export const HISTORY_PAGE_SIZE = 8;
// Pages run from newest to oldest; each page retains conversational order.
export function historyPage(groups: HistoryRow[][], page: number) {
  const pages = Math.max(1, Math.ceil(groups.length / HISTORY_PAGE_SIZE));
  const current = Math.max(1, Math.min(page, pages));
  const end = groups.length - (current - 1) * HISTORY_PAGE_SIZE;
  return {
    current,
    pages,
    rows: groups.slice(Math.max(0, end - HISTORY_PAGE_SIZE), end),
  };
}

export function groupHistory(detail: LiveDetail | null): HistoryRow[][] {
  const rows: HistoryRow[] =
    detail?.turns.flatMap((turn) => [
      ...turn.inputs.map((input, index) => ({
        id: `${turn.sequence}-u-${index}`,
        role: "user" as const,
        index,
        content: input.text,
        sequence: turn.sequence,
        time: turn.createdAt,
        complete: turn.complete,
        edited: !!input.edited,
        displayName: input.displayName,
        speakerKey: input.speakerKey,
      })),
      ...turn.replies.map((reply, index) => ({
        id: `${turn.sequence}-a-${index}`,
        role: "assistant" as const,
        index,
        content: reply.text,
        sequence: turn.sequence,
        time: turn.createdAt,
        status: reply.deliveryStatus,
        complete: turn.complete,
        edited: !!reply.edited,
      })),
    ]) ?? [];
  const groups: HistoryRow[][] = [];
  const identity = (row: HistoryRow) =>
    row.speakerKey ? `id:${row.speakerKey}` : `name:${row.displayName || ""}`;
  for (const row of rows) {
    const prior = groups.at(-1)?.[0];
    if (
      prior?.role === row.role &&
      (row.role === "assistant" || identity(prior) === identity(row))
    )
      groups.at(-1)!.push(row);
    else groups.push([row]);
  }
  return groups;
}

export function memoryAction(detail: LiveDetail, payload: object) {
  return {
    op: "context",
    id: detail.session.id,
    version: detail.session.version,
    ...payload,
  };
}
