"use client";
import { Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useAuth, useShowPrices } from "@/components/AuthContext";
import { Empty, ErrorBox, Loading, Progress, Status } from "@/components/ui";
import { ago, label, usd, useApi } from "@/lib/api";

const STATUSES = ["", "draft", "analysed", "planned", "approved", "running", "paused", "blocked", "delivered", "release_blocked", "cancelled"];

function List() {
  const { can } = useAuth();
  const showPrices = useShowPrices();
  const params = useSearchParams();
  const [status, setStatus] = useState("");
  const q = params.get("q") || "";
  const qs = new URLSearchParams({ ...(status ? { status } : {}), ...(q ? { q } : {}) }).toString();
  const { data, error, loading } = useApi<any[]>(`/projects${qs ? `?${qs}` : ""}`, 15000);
  return (
    <>
      <div className="page-h">
        <div><h1>Projects</h1><p>{q ? `Results for “${q}”` : "All requirements, enhancements and defect fixes in your organisation."}</p></div>
        <span className="spacer" />
        <select className="in" style={{ width: 190 }} value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Filter by status">
          {STATUSES.map((s) => <option key={s} value={s}>{s ? label(s) : "All statuses"}</option>)}
        </select>
        {can("projects.create") && <Link className="btn primary" href="/projects/new"><Plus size={16} /> New requirement</Link>}
      </div>
      <ErrorBox error={error} />
      {loading && !data ? <Loading /> : !data?.length ? <Empty>No projects yet.</Empty> : (
        <div className="card" style={{ padding: 0, overflowX: "auto" }}>
          <table className="table">
            <thead><tr><th>Project</th><th>Type</th><th>Status</th><th style={{ width: 180 }}>Progress</th><th>Completeness</th>{showPrices && <th>Spend / budget</th>}<th>Updated</th></tr></thead>
            <tbody>
              {data.map((p) => (
                <tr key={p.id}>
                  <td><Link href={`/projects/${p.id}`} style={{ fontWeight: 650 }}>{p.name}</Link>
                    <div className="xs faint">{p.repository?.full_name || (p.domains || []).join(", ") || p.mode && label(p.mode)}</div></td>
                  <td className="small">{label(p.kind)}</td>
                  <td><Status s={p.status} />{p.pending_approvals > 0 && <div className="xs warn" style={{ marginTop: 4 }}>{p.pending_approvals} approval(s)</div>}</td>
                  <td><Progress value={p.progress} /><div className="xs faint" style={{ marginTop: 3 }}>{p.progress}%</div></td>
                  <td className="small">{p.status === "draft" ? "—" : `${Math.round(p.completeness)}%`}</td>
                  {showPrices && <td className="small">{usd(p.spent_usd)} / {usd(p.budget_usd)}</td>}
                  <td className="small muted">{ago(p.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
export default function ProjectsPage() { return <Suspense><List /></Suspense>; }
