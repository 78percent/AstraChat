export function scopedReadUrl(path: string, accountId: string | null) {
  if (!accountId) return path;
  const split = path.indexOf("?");
  const original = split < 0 ? path : path.slice(0, split);
  const query = split < 0 ? "" : path.slice(split + 1);
  return `/api/native/accounts/${encodeURIComponent(accountId)}/proxy?${new URLSearchParams({ path: original, query })}`;
}
