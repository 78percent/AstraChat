export type Entry = {
  id: string;
  title: string;
  content: string;
  enabled: boolean;
  mode: "always" | "keyword";
  position: "before" | "after";
  keywords: string[];
};
export type Scheduled = {
  id: string;
  targetId: string;
  content: string;
  mode: "fixed" | "persona";
  repeat: "none" | "daily" | "weekly";
  at: string;
  nextRun: number | null;
  enabled: boolean;
  deleted: boolean;
  createdAt: number;
};
export type Run = {
  id: string;
  taskId: string;
  at: number;
  status: string;
  text: string;
  finishedAt?: number;
  reason?: string;
};
export type Features = {
  revision: number;
  personaId: string;
  entries: Entry[];
  schedulerEnabled: boolean;
  running: boolean;
  deliveryReady: boolean;
  timezone: string;
  targets: { id: string; label: string }[];
  tasks: Scheduled[];
  runs: Run[];
};
