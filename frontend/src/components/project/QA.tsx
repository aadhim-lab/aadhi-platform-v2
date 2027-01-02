"use client";
import { Bug, CheckCircle2, ShieldCheck, XCircle } from "lucide-react";
import { useAuth } from "@/components/AuthContext";
import { Card, Empty, Loading, Status } from "@/components/ui";
import { api, fmtDate, useApi } from "@/lib/api";

export function Gates({ gates }: { gates: any }) {
  return (
    <div className="col" style={{ gap: 2 }}>
      <div className="row" style={{ marginBottom: 8 }}>{gates.passed ? <span className="badge b-green">Release ready</span> : <span className="badge b-red">Release blocked</span>}</div>
      {gates.gates.map((g: any) => (
        <div key={g.key} className="list-item">
          {g.status === "passed" ? <CheckCircle2 size={17} className="ok" /> : g.status === "pending" ? <span className="dot" style={{ background: "#3b82f6" }} /> : <XCircle size={17} className="bad" />}
          <div style={{ flex: 1 }}><b className="small">{g.label}</b>{!g.mandatory && <span className="xs faint"> · advisory</span>}<div className="xs muted">{g.detail}</div></div>
          <Status s={g.status} />
        </div>
      ))}
    </div>
  );
}

export default function QA({ project }: { project: any }) {
  const { can } = useAuth();
  const { data, reload } = useApi<any>(`/projects/${project.id}/qa`, project.status === "running" ? 8000 : 0);
  if (!data) return <Loading />;
  const run = data.test_runs[0];
  const sev = (s: string) => data.security_findings.filter((f: any) => f.severity === s && f.status === "open").length;
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="grid g4">
        <div className="card kpi"><div className="ic" style={{ background: "#22c55e22", color: "#22c55e" }}><CheckCircle2 /></div><div><div className="l">Checks passed</div><div className="v">{run?.passed ?? "—"}</div><div className="xs faint">{run ? `${run.failed} failed · ${run.skipped} not executable offline` : "no run yet"}</div></div></div>
        <div className="card kpi"><div className="ic" style={{ background: "#f9731622", color: "#f97316" }}><Bug /></div><div><div className="l">Open defects</div><div className="v">{data.defects.filter((d: any) => ["open", "fixing"].includes(d.status)).length}</div><div className="xs faint">{data.defects.filter((d: any) => d.release_blocking && ["open", "fixing"].includes(d.status)).length} release-blocking</div></div></div>
        <div className="card kpi"><div className="ic" style={{ background: "#ef444422", color: "#ef4444" }}><ShieldCheck /></div><div><div className="l">Security (open)</div><div className="v">{sev("critical") + sev("high")}</div><div className="xs faint">{sev("critical")} critical · {sev("high")} high · {sev("medium")} medium</div></div></div>
        <div className="card kpi"><div className="ic" style={{ background: "#3b82f622", color: "#3b82f6" }}><CheckCircle2 /></div><div><div className="l">Release gates</div><div className="v">{data.readiness.gates.filter((g: any) => g.status === "passed").length}/{data.readiness.gates.length}</div><div className="xs faint">{data.readiness.passed ? "ready" : "blocked"}</div></div></div>
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,1.4fr)" }}>
        <Card title="Release readiness"><Gates gates={data.readiness} /></Card>
        <Card title="Test runs">
          {!data.test_runs.length ? <Empty>Tests run during the QA task.</Empty> : <table className="table"><thead><tr><th>When</th><th>Status</th><th>Passed</th><th>Failed</th><th>Not executed</th></tr></thead><tbody>
            {data.test_runs.map((t: any) => <tr key={t.id}><td className="small">{fmtDate(t.created_at)}</td><td><Status s={t.status} /></td><td>{t.passed}</td><td>{t.failed}</td><td>{t.skipped}</td></tr>)}</tbody></table>}
          {run?.report?.note && <p className="xs faint" style={{ marginTop: 8 }}>{run.report.note}</p>}
          {run?.report?.results?.filter((r: any) => r.status === "failed").map((r: any) => <div key={r.file} className="alert err" style={{ marginTop: 6 }}><span className="mono">{r.file}</span> — {r.detail}</div>)}
        </Card>
      </div>
      <Card title="Defects" icon={<Bug size={16} />}>
        {!data.defects.length ? <Empty>No defects recorded.</Empty> : <table className="table"><thead><tr><th>Defect</th><th>Severity</th><th>Status</th><th>Blocking</th><th /></tr></thead><tbody>
          {data.defects.map((d: any) => <tr key={d.id}><td className="small"><b>{d.title}</b><div className="xs muted">{d.description}</div></td><td><Status s={d.severity} /></td><td><Status s={d.status} /></td><td className="small">{d.release_blocking ? "Yes" : "No"}</td>
            <td>{can("qa.manage") && ["open", "fixing"].includes(d.status) && <button className="btn sm" onClick={() => api(`/projects/${project.id}/defects/${d.id}`, { method: "PATCH", json: { status: "resolved" } }).then(reload)}>Mark resolved</button>}</td></tr>)}
        </tbody></table>}
      </Card>
      <Card title="Security findings" icon={<ShieldCheck size={16} />}>
        {!data.security_findings.length ? <Empty>No findings. Secret scanning, static analysis and dependency review run in the security task.</Empty> : <table className="table"><thead><tr><th>Rule</th><th>Severity</th><th>Location</th><th>Message</th><th>Status</th></tr></thead><tbody>
          {data.security_findings.map((f: any) => <tr key={f.id}><td className="mono xs">{f.scanner}/{f.rule}</td><td><Status s={f.severity} /></td><td className="mono xs">{f.file}:{f.line}</td><td className="small">{f.message}</td><td><Status s={f.status} /></td></tr>)}
        </tbody></table>}
        <p className="xs faint" style={{ marginTop: 8 }}>Automated scans are not a security certification.</p>
      </Card>
    </div>
  );
}
