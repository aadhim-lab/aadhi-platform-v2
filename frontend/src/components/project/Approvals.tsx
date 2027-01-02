"use client";
import Link from "next/link";
import { useState } from "react";
import { useAuth, useShowPrices } from "@/components/AuthContext";
import { Empty, ErrorBox, Loading, Status } from "@/components/ui";
import { api, ago, label, usd, useApi } from "@/lib/api";

export default function ApprovalsList({ projectId, onChange }: { projectId?: string; onChange?: () => void }) {
  const { can } = useAuth();
  const showPrices = useShowPrices();
  const [filter, setFilter] = useState("pending");
  const q = new URLSearchParams({ ...(filter ? { status: filter } : {}), ...(projectId ? { project_id: projectId } : {}) }).toString();
  const { data, reload } = useApi<any[]>(`/approvals?${q}`, 15000);
  const [comment, setComment] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  async function decide(id: string, decision: string) {
    setErr(null);
    try { await api(`/approvals/${id}/decide`, { method: "POST", json: { decision, comment: comment[id] || "" } }); reload(); onChange?.(); }
    catch (e) { setErr((e as Error).message); }
  }
  return (
    <div className="col" style={{ gap: 12 }}>
      <div className="row">{["pending", "approved", "rejected", ""].map((f) => <button key={f} className={`btn sm ${filter === f ? "primary" : ""}`} onClick={() => setFilter(f)}>{f ? label(f) : "All"}</button>)}</div>
      <ErrorBox error={err} />
      {!data ? <Loading /> : !data.length ? <Empty>No {filter || ""} approvals.</Empty> : data.map((a) => (
        <div key={a.id} className="card" style={{ borderColor: a.status === "pending" ? "rgba(249,115,22,.45)" : undefined }}>
          <div className="row" style={{ flexWrap: "wrap" }}>
            <span className="chip">{label(a.kind)}</span><Status s={a.risk} text={`${label(a.risk)} risk`} /><b>{a.title}</b><span className="spacer" />
            <Status s={a.status} /><span className="xs faint">{ago(a.created_at)} · by {a.requested_by}</span>
          </div>
          {!projectId && a.project_name && <Link href={`/projects/${a.project_id}`} className="small gold">{a.project_name}</Link>}
          <p className="small" style={{ marginTop: 8, lineHeight: 1.55 }}>{a.summary}</p>
          {a.payload?.estimate && <div className="small muted" style={{ marginTop: 6 }}>{showPrices && <>Estimated cost {usd(a.payload.estimate.cost_range_usd[0])} – {usd(a.payload.estimate.cost_range_usd[1])} · </>}{a.payload.estimate.tasks} tasks</div>}
          {!!a.payload?.assumptions?.length && <ul className="clean small" style={{ marginTop: 8 }}>{a.payload.assumptions.map((x: any, i: number) => <li key={i}>[{x.risk}] {x.text}</li>)}</ul>}
          {a.payload?.proposed_budget && <div className="small" style={{ marginTop: 6 }}>{showPrices ? <>Proposed budget: <b>{usd(a.payload.proposed_budget)}</b> (current {usd(a.payload.current_budget)})</> : "This project needs more budget to continue. Contact us for a quote."}</div>}
          {a.comment && <div className="xs muted" style={{ marginTop: 6 }}>Comment: {a.comment}</div>}
          {a.status === "pending" && can("approvals.decide") && (
            <div className="row" style={{ marginTop: 12 }}>
              <input className="in" placeholder="Comment (optional, recorded in audit trail)" value={comment[a.id] || ""} onChange={(e) => setComment({ ...comment, [a.id]: e.target.value })} />
              <button className="btn danger" onClick={() => decide(a.id, "rejected")}>Reject</button>
              <button className="btn primary" onClick={() => decide(a.id, "approved")}>Approve</button>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
