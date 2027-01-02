"use client";
import { Download, Package, Rocket, Undo2 } from "lucide-react";
import { FormEvent, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, Empty, ErrorBox, Field, Loading, Status } from "@/components/ui";
import { api, fmtDate, useApi } from "@/lib/api";
import Mobile from "./Mobile";
import Preview from "./Preview";
import { Gates } from "./QA";

export default function Delivery({ project }: { project: any }) {
  const { can } = useAuth();
  const { data, reload } = useApi<any>(`/projects/${project.id}/delivery`, 10000);
  const [env, setEnv] = useState("production");
  const [url, setUrl] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  if (!data) return <Loading />;
  const latest = data.releases[0];
  async function call(path: string, json: unknown) {
    setErr(null);
    try { await api(`/projects/${project.id}${path}`, { method: "POST", json }); reload(); } catch (e) { setErr((e as Error).message); }
  }
  return (
    <div className="col" style={{ gap: 16 }}>
      <ErrorBox error={err} />
      <Preview project={project} />
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.2fr) minmax(0,1fr)" }}>
        <Card title="Handover package" icon={<Package size={16} />}>
          {!latest ? <Empty>The release package is assembled by the final release-gate task.</Empty> : <>
            <div className="row" style={{ marginBottom: 10 }}><b>Release {latest.version}</b><Status s={latest.passed ? "passed" : "release_blocked"} text={latest.passed ? "Gates passed" : "Gates failed"} /><span className="spacer" />
              <a className="btn primary sm" href={`/api/v1/projects/${project.id}/package`}><Download size={14} /> Download package</a></div>
            <p className="small muted">{latest.notes}</p>
            <div className="xs faint" style={{ marginTop: 6 }}>Includes source, migrations, tests, deployment manifests, documentation and RELEASE_MANIFEST.json with gate evidence.</div>
            {!!data.documents.length && <><div className="hr" /><div className="xs faint" style={{ marginBottom: 6 }}>Documentation</div><div className="row" style={{ flexWrap: "wrap" }}>{data.documents.map((d: string) => <span key={d} className="chip mono">{d}</span>)}</div></>}
          </>}
        </Card>
        <Card title="Production gates"><Gates gates={data.gates} /></Card>
      </div>
      <Mobile project={project} />
      <Card title="Deployments" icon={<Rocket size={16} />} actions={latest && can("deploy.execute") && (
        <form className="row" onSubmit={(e: FormEvent) => { e.preventDefault(); call("/deployments", { environment: env, target: "docker_compose" }); }}>
          <select className="in" value={env} onChange={(e) => setEnv(e.target.value)} style={{ width: 150 }}><option value="production">Production</option><option value="staging">Staging</option><option value="preview">Preview</option></select>
          <button className="btn primary sm">Request deployment</button>
        </form>)}>
        <Alert kind="info">Deployment always requires an approval. A deployment is marked <b>live</b> only after ASF's health checks against the deployed URL succeed.</Alert>
        <div style={{ height: 10 }} />
        {!data.deployments.length ? <Empty>No deployments yet.</Empty> : data.deployments.map((d: any) => (
          <div key={d.id} className="list-item">
            <Rocket size={16} className="gold" />
            <div style={{ flex: 1 }}>
              <div className="row"><b className="small">{d.environment} · release {d.manifest?.release}</b><Status s={d.status} /></div>
              <div className="xs muted">{d.url || "URL not reported yet"} · {fmtDate(d.created_at)}{d.rollback_ref ? ` · rollback → ${d.rollback_ref}` : ""}</div>
              {d.health?.checks && <div className="xs faint">Health: {d.health.healthy ? "healthy" : "unhealthy"} · {d.health.checks.map((c: any) => c.status ?? c.error).join(", ")}</div>}
              {d.status === "approved" && can("deploy.execute") && (
                <div className="row" style={{ marginTop: 8 }}>
                  <Field label="Deployed URL"><input className="in" placeholder="https://app.example.com" value={url[d.id] || ""} onChange={(e) => setUrl({ ...url, [d.id]: e.target.value })} /></Field>
                  <button className="btn blue sm" style={{ alignSelf: "flex-end" }} onClick={() => call(`/deployments/${d.id}/report`, { url: url[d.id] })}>Verify deployment</button>
                </div>)}
            </div>
            {d.status === "live" && can("deploy.execute") && <button className="btn sm danger" onClick={() => call(`/deployments/${d.id}/rollback`, {})}><Undo2 size={14} /> Roll back</button>}
          </div>
        ))}
      </Card>
    </div>
  );
}
