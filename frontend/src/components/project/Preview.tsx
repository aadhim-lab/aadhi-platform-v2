"use client";
import { ExternalLink, Eye, Square } from "lucide-react";
import { useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, ErrorBox, Spinner, Status } from "@/components/ui";
import { api, fmtDate, useApi } from "@/lib/api";

const BUSY = ["queued", "building", "starting"];

export default function Preview({ project }: { project: any }) {
  const { can } = useAuth();
  const { data, reload } = useApi<any>(`/projects/${project.id}/previews/latest`, 5000);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showLog, setShowLog] = useState(false);
  if (!data || !data.enabled) return null;
  const pv = data.preview;
  const active = pv && (BUSY.includes(pv.status) || pv.status === "running");

  async function start() {
    setErr(null); setBusy(true);
    try { await api(`/projects/${project.id}/previews`, { method: "POST" }); reload(); } catch (e) { setErr((e as Error).message); }
    setBusy(false);
  }
  async function stop() {
    setErr(null);
    try { await api(`/projects/${project.id}/previews/${pv.id}`, { method: "DELETE" }); reload(); } catch (e) { setErr((e as Error).message); }
  }

  const actions = can("workflow.run") && (
    <div className="row">
      {active && <button className="btn sm" onClick={stop}><Square size={14} /> Stop</button>}
      <button className="btn primary sm" disabled={busy || (pv && BUSY.includes(pv.status))} onClick={start}>
        {busy ? <Spinner size={14} /> : <Eye size={14} />} {pv ? "New preview" : "Preview"}
      </button>
    </div>);

  return (
    <Card title="Try the app (preview)" icon={<Eye size={16} />} actions={actions}>
      <ErrorBox error={err} />
      {!pv ? <p className="small muted">Run the app as it is now at a temporary link, before anything is pushed to GitHub. It gets a throwaway database, has no internet access, and stops after 24 hours.</p> : <>
        <div className="row" style={{ marginBottom: 8 }}>
          <Status s={pv.status} />
          <span className="small">{pv.step}</span>
          {BUSY.includes(pv.status) && <Spinner size={14} />}
          <span className="spacer" />
          {pv.expires_at && pv.status === "running" && <span className="xs faint">Stops {fmtDate(pv.expires_at)}</span>}
        </div>
        {pv.status === "running" && pv.url && (
          <div className="row" style={{ marginBottom: 8 }}>
            <a className="btn blue sm" href={pv.url} target="_blank" rel="noopener noreferrer"><ExternalLink size={14} /> Open preview</a>
            <input className="in mono xs" readOnly value={pv.url} onFocus={(e) => e.currentTarget.select()} style={{ flex: 1 }} />
          </div>)}
        {pv.status === "failed" && <Alert kind="err">{pv.error || "The preview stopped."} Use the log below, or press Fix and re-check to send the problem back to the build.</Alert>}
        {pv.plan && (pv.plan.frontend || pv.plan.backend) && (
          <div className="xs muted" style={{ marginTop: 6 }}>
            {pv.plan.frontend && <>Web: {pv.plan.frontend.dir} ({pv.plan.frontend.kind}) · </>}
            {pv.plan.backend && <>Server: {pv.plan.backend.dir} ({pv.plan.backend.kind}) · </>}
            {pv.plan.services?.length ? <>Throwaway {pv.plan.services.join(", ")}</> : <>No database</>}
            {pv.plan.migrations ? <> · {pv.plan.migrations} SQL file(s) run</> : null}
          </div>)}
        {!!pv.plan?.notes?.length && <ul className="xs faint" style={{ margin: "6px 0 0 16px" }}>{pv.plan.notes.map((n: string) => <li key={n}>{n}</li>)}</ul>}
        {(pv.build_log || pv.app_log) && <>
          <button className="btn ghost sm" style={{ marginTop: 8 }} onClick={() => setShowLog(!showLog)}>{showLog ? "Hide log" : "Show log"}</button>
          {showLog && <pre className="mono xs" style={{ maxHeight: 320, overflow: "auto", whiteSpace: "pre-wrap", marginTop: 6 }}>
            {pv.build_log && `--- build\n${pv.build_log}\n`}{pv.app_log && `--- app\n${pv.app_log}`}</pre>}
        </>}
      </>}
    </Card>
  );
}
