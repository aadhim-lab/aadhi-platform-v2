"use client";
import { ExternalLink, GitBranch, GitCommit, GitPullRequest, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { Alert, Card, Empty, ErrorBox, Loading, Status } from "@/components/ui";
import { api, ago, fmtDate, useApi } from "@/lib/api";

export default function Repository({ project }: { project: any }) {
  const { data, reload } = useApi<any>(`/projects/${project.id}/repository`, 15000);
  const [err, setErr] = useState<string | null>(null);
  if (!data) return <Loading />;
  if (!data.repository) return <Empty>No repository is connected to this project. Connect GitHub under <Link className="gold" href="/integrations">Integrations</Link>, then link a repository from the project header. ASF always publishes to a new <code>asf/*</code> branch with a pull request.</Empty>;
  const r = data.repository, d = r.discovery || {};
  return (
    <div className="col" style={{ gap: 16 }}>
      <ErrorBox error={err} />
      <div className="grid g2">
        <Card title={r.full_name} icon={<GitBranch size={16} />} actions={<a className="btn sm" href={r.url} target="_blank" rel="noreferrer"><ExternalLink size={14} /> GitHub</a>}>
          <dl className="kv">
            <dt>Default branch</dt><dd>{r.default_branch}</dd>
            <dt>Visibility</dt><dd>{r.private ? "Private" : "Public"}</dd>
            <dt>Push policy</dt><dd>{project.delivery_policy === "pr_first" ? "Pull request first (Mode A)" : project.delivery_policy}</dd>
            {d.baseline_sha && <><dt>Baseline</dt><dd className="mono small">{d.baseline_sha.slice(0, 12)} — {d.baseline_message}</dd></>}
            {d.stack && <><dt>Stack</dt><dd>{d.stack.join(", ") || "—"}</dd></>}
            {d.file_count != null && <><dt>Files</dt><dd>{d.file_count} · {d.tests?.length ?? 0} test files · {d.ci?.length ?? 0} CI workflows</dd></>}
          </dl>
        </Card>
        <Card title="Publication" icon={<GitPullRequest size={16} />} actions={<button className="btn sm" onClick={() => api(`/projects/${project.id}/repository/refresh`, { method: "POST" }).then(reload).catch((e) => setErr(e.message))}><RefreshCw size={14} /> Refresh CI</button>}>
          {data.publication ? <div className="col" style={{ gap: 6 }}>
            <div className="row"><Status s={data.publication.status} /><span className="small muted">attempt {data.publication.attempts} · {ago(data.publication.updated_at)}</span></div>
            {data.publication.error && <Alert kind={data.publication.status === "failed" ? "err" : "warn"}>{data.publication.error}{data.publication.status === "queued" ? " — will retry automatically; work is preserved." : ""}</Alert>}
          </div> : <span className="small muted">Publication runs after the release gate task completes.</span>}
          {data.pull_requests.map((pr: any) => (
            <div key={pr.id} className="list-item"><GitPullRequest size={16} className="gold" />
              <div style={{ flex: 1 }}><a href={pr.url} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}>#{pr.number} {pr.title}</a>
                <div className="xs muted">{pr.head} → {pr.base}</div>
                {pr.checks?.runs && <div className="row" style={{ flexWrap: "wrap", marginTop: 4 }}>{pr.checks.runs.map((c: any) => <Status key={c.name} s={c.conclusion || c.status} text={c.name} />)}</div>}
              </div><Status s={pr.state} /></div>
          ))}
        </Card>
      </div>
      <Card title="Commits" icon={<GitCommit size={16} />}>
        {!data.commits.length ? <Empty>No commits yet.</Empty> : <table className="table"><thead><tr><th>SHA</th><th>Branch</th><th>Message</th><th>Files</th><th>When</th></tr></thead><tbody>
          {data.commits.map((c: any) => <tr key={c.id}><td className="mono small">{c.sha.slice(0, 10)}</td><td className="small">{c.branch}</td><td className="small">{c.message.split("\n")[0]}</td><td className="small">{c.files.length}</td><td className="small muted">{fmtDate(c.created_at)}</td></tr>)}
        </tbody></table>}
      </Card>
    </div>
  );
}
