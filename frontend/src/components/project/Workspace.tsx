"use client";
import { FileText, GitFork, RotateCcw, Send } from "lucide-react";
import { useState } from "react";
import { useAuth, useShowPrices } from "@/components/AuthContext";
import { Card, Empty, ErrorBox, Loading, Modal, Status } from "@/components/ui";
import { api, fmtDate, label, usd, useApi } from "@/lib/api";

export function TaskModal({ projectId, taskId, onClose }: { projectId: string; taskId: string; onClose: () => void }) {
  const { can } = useAuth();
  const showPrices = useShowPrices();
  const { data, reload } = useApi<any>(`/projects/${projectId}/tasks/${taskId}`, 4000);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState<string | null>(null);
  if (!data) return <Modal title="Task" onClose={onClose}><Loading /></Modal>;
  async function act(path: string, json?: unknown) {
    setErr(null);
    try { await api(`/projects/${projectId}/tasks/${taskId}/${path}`, { method: "POST", json }); setMsg(""); reload(); }
    catch (e) { setErr((e as Error).message); }
  }
  return (
    <Modal title={<span className="row"><span className="chip mono">{data.key}</span>{data.title}</span>} onClose={onClose} wide>
      <div className="row" style={{ flexWrap: "wrap", marginBottom: 12 }}>
        <Status s={data.status} /><span className="chip">{label(data.kind)}</span><span className="chip">{label(data.capability)}</span>
        <span className="small muted">Attempts {data.attempts}/{data.max_attempts}{showPrices && <> · Cost {usd(data.cost_usd)} · Budget {usd(data.budget_usd)}</>}</span>
        <span className="spacer" />
        {data.status === "blocked" && can("workflow.run") && <button className="btn sm" onClick={() => act("retry")}><RotateCcw size={14} /> Retry</button>}
      </div>
      <ErrorBox error={err} />
      {data.error && <div className="alert err" style={{ marginBottom: 12 }}>{data.error}</div>}
      <div className="grid g2" style={{ marginBottom: 12 }}>
        <div><div className="xs faint">Objective</div><div className="small">{data.objective}</div></div>
        <div><div className="xs faint">Expected output</div><div className="small">{data.expected_output}</div></div>
        <div><div className="xs faint">Permission scope</div><div className="row" style={{ flexWrap: "wrap" }}>{data.permission_scope.map((p: string) => <span key={p} className="chip mono">{p}</span>)}</div></div>
        <div><div className="xs faint">Timing</div><div className="small">Started {fmtDate(data.started_at)} · Finished {fmtDate(data.finished_at)}</div></div>
      </div>
      {data.output?.summary && <><div className="xs faint">Output summary</div><pre className="code" style={{ whiteSpace: "pre-wrap", marginBottom: 12 }}>{data.output.summary}</pre></>}
      {!!data.output?.files?.length && <div className="row" style={{ flexWrap: "wrap", marginBottom: 12 }}>{data.output.files.map((f: string) => <span key={f} className="chip mono">{f}</span>)}</div>}
      <div className="xs faint" style={{ marginBottom: 6 }}>Agent log</div>
      <div className="console">
        {!data.messages.length && <span className="faint">No activity yet.</span>}
        {data.messages.map((m: any) => (
          <div key={m.id} className="ln"><span className="t">{new Date(m.created_at).toLocaleTimeString()}</span><span className={`lv-${m.level}`}>{m.level.toUpperCase()}</span><span className="k">{m.kind}</span><span style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{m.content}</span></div>
        ))}
      </div>
      {can("workflow.run") && (
        <form className="row" style={{ marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); if (msg.trim()) act("intervene", { message: msg }); }}>
          <input className="in" value={msg} onChange={(e) => setMsg(e.target.value)} placeholder="Add guidance for this agent (recorded in the audit trail)…" />
          <button className="btn blue" type="submit"><Send size={14} /> Send</button>
        </form>
      )}
    </Modal>
  );
}

export default function Workspace({ project }: { project: any }) {
  const { data } = useApi<any>(`/projects/${project.id}/graph`, ["running", "paused"].includes(project.status) ? 5000 : 0);
  const files = useApi<any[]>(`/projects/${project.id}/workspace`, project.status === "running" ? 15000 : 0);
  const [open, setOpen] = useState<string | null>(null);
  const [file, setFile] = useState<{ path: string; content: string } | null>(null);
  if (!data) return <Loading />;
  if (!data.tasks.length) return <Empty>The task graph appears once the plan is created.</Empty>;
  const byId: Record<string, any> = Object.fromEntries(data.tasks.map((t: any) => [t.id, t]));
  const depsOf = (id: string) => data.edges.filter((e: any) => e.to === id).map((e: any) => byId[e.from]?.key).filter(Boolean);
  return (
    <div className="col" style={{ gap: 16 }}>
      <Card title="Task dependency graph" icon={<GitFork size={16} />} actions={<span className="xs faint">{data.tasks.length} tasks · {data.edges.length} dependencies</span>}>
        <div className="dag">
          {data.milestones.map((m: any) => {
            const tasks = data.tasks.filter((t: any) => t.milestone_id === m.id);
            const done = tasks.filter((t: any) => t.status === "done").length;
            return (
              <div key={m.id} className="dag-col">
                <h4>{m.name} <span className="faint">({done}/{tasks.length})</span></h4>
                {tasks.map((t: any) => (
                  <div key={t.id} className={`task s-${t.status}`} onClick={() => setOpen(t.id)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && setOpen(t.id)}>
                    <div className="row xs"><span className="mono faint">{t.key}</span><span className="spacer" /><Status s={t.status} /></div>
                    <div className="small" style={{ fontWeight: 600, margin: "5px 0" }}>{t.title}</div>
                    <div className="row xs muted">
                      {t.agent && <span className="row" style={{ gap: 5 }}><i className="dot" style={{ background: t.agent.color, margin: 0 }} />{t.agent.name}</span>}
                      {t.cycles > 0 && <span className="badge b-orange plain">cycle {t.cycles}</span>}
                    </div>
                    {!!depsOf(t.id).length && <div className="xs faint" style={{ marginTop: 4 }}>after {depsOf(t.id).join(", ")}</div>}
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </Card>
      <Card title="Workspace files" icon={<FileText size={16} />} actions={<span className="xs faint">{files.data?.length ?? 0} files · isolated per project</span>}>
        {!files.data?.length ? <Empty>Generated source, documents and manifests appear here as agents complete tasks.</Empty> : (
          <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,2.2fr)" }}>
            <div className="col" style={{ gap: 2, maxHeight: 560, overflow: "auto" }}>
              {files.data.map((f) => (
                <button key={f.path} className="btn ghost sm" style={{ justifyContent: "flex-start", color: file?.path === f.path ? "var(--gold-2)" : undefined }}
                  onClick={() => api(`/projects/${project.id}/workspace/file?path=${encodeURIComponent(f.path)}`).then(setFile)}>
                  <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{f.path}</span><span className="spacer" /><span className="faint">{(f.size / 1024).toFixed(1)}k</span>
                </button>
              ))}
            </div>
            <div>{file ? <pre className="code"><code>{file.content}</code></pre> : <Empty>Select a file to view its contents.</Empty>}</div>
          </div>
        )}
      </Card>
      {open && <TaskModal projectId={project.id} taskId={open} onClose={() => setOpen(null)} />}
    </div>
  );
}
