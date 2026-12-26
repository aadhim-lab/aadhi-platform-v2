"use client";
import { Camera, Image as ImageIcon } from "lucide-react";
import { FormEvent, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, Empty, ErrorBox, Field, Loading, Modal, Status } from "@/components/ui";
import { api, fmtDate, label, useApi } from "@/lib/api";

export default function Results({ project }: { project: any }) {
  const { can } = useAuth();
  const { data, reload } = useApi<any>(`/projects/${project.id}/evidence`, 8000);
  const docs = useApi<any[]>(`/projects/${project.id}/artifacts`);
  const [url, setUrl] = useState("");
  const [phase, setPhase] = useState("current");
  const [err, setErr] = useState<string | null>(null);
  const [view, setView] = useState<any>(null);
  if (!data) return <Loading />;
  async function capture(e: FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api(`/projects/${project.id}/evidence/capture`, { method: "POST", json: { url, phase, scenario: `Capture ${url}` } }); setUrl(""); reload(); }
    catch (e) { setErr((e as Error).message); }
  }
  const img = (id: string) => `/api/v1/projects/${project.id}/artifacts/${id}/download`;
  const groups: Record<string, any[]> = {};
  for (const ev of data.items) (groups[ev.phase] ||= []).push(ev);
  const pendingJobs = data.jobs.filter((j: any) => j.status !== "done");
  return (
    <div className="col" style={{ gap: 16 }}>
      <Alert kind="info">Every image here is captured by a headless browser from a real rendered state and is tagged with its route, viewport, environment and build. Wireframe renders are labelled as designs, not running software.</Alert>
      {can("projects.edit") && <Card title="Capture a running application" icon={<Camera size={16} />}>
        <form className="row" onSubmit={capture} style={{ flexWrap: "wrap" }}>
          <input className="in" style={{ flex: 1, minWidth: 260 }} type="url" required placeholder="https://preview.example.com" value={url} onChange={(e) => setUrl(e.target.value)} />
          <select className="in" style={{ width: 170 }} value={phase} onChange={(e) => setPhase(e.target.value)}>
            <option value="baseline">Baseline (before)</option><option value="after">After change</option><option value="current">Current</option>
          </select>
          <button className="btn primary">Capture desktop, tablet & mobile</button>
        </form>
        <ErrorBox error={err} />
        {!!pendingJobs.length && <div className="col" style={{ gap: 4, marginTop: 10 }}>{pendingJobs.map((j: any) => <div key={j.id} className="row xs"><Status s={j.status} /><span className="muted">{j.payload.url || j.payload.workspace_file}</span>{j.error && <span className="bad">{j.error}</span>}</div>)}</div>}
      </Card>}
      {!data.items.length ? <Empty>No visual evidence yet. Wireframes are rendered automatically after the design task; capture a preview or deployed URL above.</Empty> :
        Object.entries(groups).map(([phase, items]) => (
          <Card key={phase} title={phase === "design" ? "Design renders (wireframes)" : `${label(phase)} screenshots`} icon={<ImageIcon size={16} />}>
            <div className="gallery">
              {items.map((ev) => (
                <button key={ev.id} className="shot" style={{ padding: 0, cursor: "zoom-in", color: "inherit", textAlign: "left", font: "inherit" }} onClick={() => setView(ev)}>
                  <img src={img(ev.artifact_id)} alt={`${ev.route} at ${ev.viewport}`} loading="lazy" />
                  <div className="meta"><div className="row"><b className="small" style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{ev.route}</b><span className="spacer" /><Status s={ev.result} /></div>
                    <div className="xs muted">{ev.viewport} · {ev.environment}</div><div className="xs faint">{fmtDate(ev.captured_at)}{ev.commit_sha ? ` · ${ev.commit_sha.slice(0, 8)}` : ""}</div></div>
                </button>
              ))}
            </div>
          </Card>
        ))}
      <Card title="Artifacts">
        {!docs.data?.length ? <Empty>No artifacts yet.</Empty> : <table className="table"><thead><tr><th>Name</th><th>Kind</th><th>Size</th><th>SHA-256</th><th>Created</th><th /></tr></thead><tbody>
          {docs.data.map((a) => <tr key={a.id}><td className="small">{a.name}</td><td><span className="chip">{a.kind}</span></td><td className="small">{(a.size / 1024).toFixed(1)} KB</td>
            <td className="mono xs faint">{a.sha256.slice(0, 16)}…</td><td className="small muted">{fmtDate(a.created_at)}</td>
            <td><a className="btn sm" href={img(a.id)} target="_blank" rel="noreferrer">Download</a></td></tr>)}
        </tbody></table>}
      </Card>
      {view && <Modal title={`${view.route} — ${view.viewport}`} onClose={() => setView(null)} wide>
        <img src={img(view.artifact_id)} alt="" style={{ width: "100%", borderRadius: 10, border: "1px solid var(--border)" }} />
        <dl className="kv" style={{ marginTop: 12 }}><dt>Source</dt><dd className="small">{view.url}</dd><dt>Environment</dt><dd>{view.environment}</dd><dt>Scenario</dt><dd>{view.scenario}</dd><dt>Build</dt><dd className="mono">{view.commit_sha || "—"}</dd><dt>Captured</dt><dd>{fmtDate(view.captured_at)}</dd></dl>
      </Modal>}
    </div>
  );
}
