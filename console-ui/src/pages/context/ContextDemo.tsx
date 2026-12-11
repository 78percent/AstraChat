import { useRef, useState } from "react";
import { App, Button, Tag } from "antd";
import { type LiveDetail } from "../../api/live-data";
import { createContextDemo, updateContextDemo } from "./demo-data";
import type { Mutate } from "./types";
import { ContextPanel } from "./ContextPanel";

export function ContextDemo() {
  const { modal, message } = App.useApp();
  const [data, setData] = useState(createContextDemo);
  const savedBackups = useRef(new Map<string, LiveDetail>());
  const [selected, select] = useState("demo-group-weekend");
  const detail = data.find((d) => d.session.id === selected) || null;
  const mutate: Mutate = async (payload) => {
    const change = payload as { action: string; backup?: boolean };
    const snapshot =
      change.action === "clear" && change.backup !== false && detail
        ? structuredClone(detail)
        : null;
    const backupId = snapshot ? `demo-backup-${Date.now()}` : "";
    if (snapshot) savedBackups.current.set(backupId, snapshot);
    setData((prior) => {
      const next = updateContextDemo(prior, selected, payload);
      if (snapshot) {
        const updated = next.find((d) => d.session.id === selected)!;
        updated.backups = [
          ...(updated.backups || []),
          { id: backupId, createdAt: Date.now() / 1000 },
        ];
      }
      return next;
    });
    message.success("示例已更新");
  };
  return (
    <>
      <div className="context-preview-bar">
        <Tag>示例预览</Tag>
        <Button type="link" href="/#/context">
          返回真实数据
        </Button>
      </div>
      <ContextPanel
        sessions={data.map((d) => d.session)}
        selected={selected}
        select={select}
        detail={detail}
        loading={false}
        personaName="小叶"
        refresh={() => {
          savedBackups.current.clear();
          setData(createContextDemo());
        }}
        mutate={mutate}
        restore={() => {
          const snapshot = savedBackups.current.get(
            detail?.backups?.at(-1)?.id || "",
          );
          if (snapshot)
            modal.confirm({
              title: "恢复示例备份？",
              okText: "恢复",
              cancelText: "取消",
              onOk: () =>
                setData((prior) =>
                  prior.map((d) =>
                    d.session.id === selected
                      ? { ...structuredClone(snapshot), backups: d.backups }
                      : d,
                  ),
                ),
            });
        }}
        clear={(backup) =>
          modal.confirm({
            title: "清空示例会话？",
            content: backup ? "清空前保留示例备份。" : "本次不创建备份。",
            okText: "清空",
            cancelText: "取消",
            onOk: () => mutate({ action: "clear", backup }),
          })
        }
      />
    </>
  );
}
