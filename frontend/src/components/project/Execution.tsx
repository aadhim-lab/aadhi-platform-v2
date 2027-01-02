"use client";
import { CheckCircle2, Circle, Loader2, Terminal, XCircle } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Card, Empty, Progress, Status } from "@/components/ui";
import { label, useApi } from "@/lib/api";
import { TaskModal } from "./Workspace";

export default function Execution({ project }: { project: any }) {
  const live = ["running"].includes(project.status);
  const graph = useApi<any>(`/projects/${project.id}/graph`, live ? 3000 : 0);
  const logs = useApi<any[]>(`/projects/${project.id}/logs?limit=400`, live ? 3000 : 0);
  const runs = useApi<any>(`/projects/${project.id}/runs`, live ? 8000 : 0);
  const [follow, setFollow] = useState(true);
  const [open, setOpen] = useState<string | null>(null);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => { if (follow && box.current) box.current.scrollTop = box.current.scrollHeight; }, [logs.data, follow]);
  const tasks = graph.data?.tasks || [];
  const running = tasks.filter((t: any) => t.status === "running");
  const blocked = tasks.filter((t: any) => t.status === "blocked");
  const icon = (s: string) => s === "done" ? <CheckCircle2 size={17} className="ok" /> : s === "running" ? <Loader2 size={17} className="spin gold" /> :
    s === "blocked" ? <XCircle size={17} className="bad" /> : <Circle size={17} className="faint" />;
  return (
    <div className="col" style={{ gap: 16 }}>
      {!!blocked.length && <div className="alert err"><XCircle size={16} /><div><b>Blocked:</b> {blocked.map((t: any) => `${t.key} — ${t.error}`).join(" · ")}<div className="xs" style={{ marginTop: 4 }}>Open the task to read the agent log, add guidance and retry.</div></div></div>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,2fr)" }}>
        <Card title="Timeline">
          <div className="col" style={{ gap: 2 }}>
            <div className="row small" style={{ marginBottom: 8 }}><span className="muted">Overall</span><span className="spacer" /><b>{project.progress}%</b></div>
            <Progress value={project.progress} />
            <div style={{ height: 10 }} />
            {tasks.map((t: any) => (
              <button key={t.id} className="row btn ghost" style={{ justifyContent: "flex-start", padding: "6px 4px", color: "inherit" }} onClick={() => setOpen(t.id)}>
                {icon(t.status)}<div style={{ textAlign: "left", flex: 1 }}><div className="small" style={{ fontWeight: 600 }}>{t.title}</div>
                  <div className="xs faint">{t.key} · {t.agent?.name ?? label(t.capability)}{t.attempts > 1 ? ` · attempt ${t.attempts}` : ""}</div></div>
                <Status s={t.status} />
              </button>
            ))}
            {!tasks.length && <Empty>No plan yet.</Empty>}
          </div>
        </Card>
        <div className="col" style={{ gap: 16 }}>
          <Card title="Live agent console" icon={<Terminal size={16} />} actions={<>
            {live && <span className="badge b-green pulse">Live</span>}
            <label className="row xs muted"><input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow</label></>}>
            <div className="console" ref={box} style={{ minHeight: 360 }}>
              {!logs.data?.length && <span className="faint">Waiting for agent activity…</span>}
              {logs.data?.map((m) => (
                <div key={m.id} className="ln"><span className="t">{new Date(m.created_at).toLocaleTimeString()}</span>
                  <span className={`lv-${m.level}`}>{m.level.toUpperCase()}</span><span className="k">{m.task_key || "-"}</span>
                  <span style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{m.content}</span></div>
              ))}
            </div>
          </Card>
          <Card title="Now running">
            {!running.length ? <span className="small muted">{project.status === "running" ? "Dispatching next ready task…" : `Execution is ${label(project.status).toLowerCase()}.`}</span> :
              running.map((t: any) => <div key={t.id} className="list-item"><Loader2 size={16} className="spin gold" /><div><b className="small">{t.title}</b><div className="xs muted">{t.agent?.name}</div></div></div>)}
          </Card>
          <Card title="Durable checkpoints">
            <div className="col" style={{ gap: 4, maxHeight: 220, overflow: "auto" }}>
              {runs.data?.checkpoints?.slice(0, 60).map((c: any) => (
                <div key={c.id} className="row xs"><span className="mono faint">{new Date(c.created_at).toLocaleTimeString()}</span><span className="chip mono">{c.event}</span>
                  <span className="muted" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{c.state?.summary || c.state?.error || ""}</span></div>
              ))}
              {!runs.data?.checkpoints?.length && <span className="small muted">Checkpoints are written at every state transition so execution survives worker restarts.</span>}
            </div>
          </Card>
        </div>
      </div>
      {open && <TaskModal projectId={project.id} taskId={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
