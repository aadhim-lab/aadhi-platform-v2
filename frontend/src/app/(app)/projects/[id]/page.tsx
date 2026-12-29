"use client";
import { Archive,
  Bot, CheckSquare, ClipboardList, Code2, FileSearch, GitBranch, Image as ImageIcon, Package, Pause, Play, Plus, RotateCcw,
  Plug, ShieldCheck, Square, Terminal, Wand2, Wrench,
} from "lucide-react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { useAuth, useShowPrices } from "@/components/AuthContext";
import { RequestQuote } from "@/components/RequestQuote";
import Analysis from "@/components/project/Analysis";
import ApprovalsList from "@/components/project/Approvals";
import Connections from "@/components/project/Connections";
import Delivery from "@/components/project/Delivery";
import Execution from "@/components/project/Execution";
import QA from "@/components/project/QA";
import Repository from "@/components/project/Repository";
import Results from "@/components/project/Results";
import Team from "@/components/project/Team";
import Workspace from "@/components/project/Workspace";
import { ErrorBox, Field, Loading, Modal, Progress, Spinner, Status } from "@/components/ui";
import { api, label, usd, useApi } from "@/lib/api";

const TABS = [
  { k: "analysis", t: "Analysis", i: FileSearch },
  { k: "team", t: "Team", i: Bot },
  { k: "workspace", t: "Workspace", i: ClipboardList },
  { k: "execution", t: "Live execution", i: Terminal },
  { k: "repository", t: "Code & repository", i: GitBranch },
  { k: "results", t: "Design & results", i: ImageIcon },
  { k: "qa", t: "QA centre", i: ShieldCheck },
  { k: "connections", t: "Connections", i: Plug },
  { k: "approvals", t: "Approvals", i: CheckSquare },
  { k: "delivery", t: "Delivery", i: Package },
];
const STEPS = [
  ["Requirement", ["draft"]], ["Analysis", ["analysed"]], ["Plan & approve", ["planned", "approved"]],
  ["Build & verify", ["running", "paused", "blocked"]], ["Release", ["delivered", "release_blocked"]],
] as const;

function ProjectView() {
  const { id } = useParams<{ id: string }>();
  const params = useSearchParams();
  const router = useRouter();
  const { can } = useAuth();
  const showPrices = useShowPrices();
  const tab = params.get("tab") || "analysis";
  const { data: p, error, reload } = useApi<any>(`/projects/${id}`, 6000);
  const repos = useApi<any>(can("projects.edit") ? "/integrations/github" : null);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [addReq, setAddReq] = useState(false);
  const [reqText, setReqText] = useState("");
  if (!p) return error ? <ErrorBox error={error} /> : <Loading />;
  const stepIdx = Math.max(0, STEPS.findIndex(([, s]) => (s as readonly string[]).includes(p.status)));
  async function act(path: string, name: string, json?: unknown) {
    setBusy(name); setErr(null);
    try { await api(`/projects/${id}${path}`, { method: path ? "POST" : "PATCH", json }); await reload(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(""); }
  }
  const go = (k: string) => router.replace(`/projects/${id}?tab=${k}`, { scroll: false });
  const btn = (show: boolean, path: string, name: string, Icon: any, cls = "") => show && (
    <button className={`btn ${cls}`} disabled={!!busy} onClick={() => act(path, name)}>{busy === name ? <Spinner /> : <Icon size={16} />} {name}</button>
  );
  return (
    <>
      <div className="page-h">
        <div style={{ minWidth: 0 }}>
          <div className="row" style={{ flexWrap: "wrap" }}><h1>{p.name}</h1><Status s={p.status} /><span className="chip">{label(p.kind)}</span>{p.mode && <span className="chip">{label(p.mode)}</span>}</div>
          <p className="small">{p.repository ? <>Repository <b>{p.repository.full_name}</b> · </> : null}{showPrices && <>Spend {usd(p.spent_usd)} of {usd(p.budget_usd)} · </>}Correlation <span className="mono">{p.correlation_id.slice(0, 12)}</span></p>
        </div>
        <span className="spacer" />
        {!showPrices && <RequestQuote projectId={p.id} />}
        {can("projects.edit") && <button className="btn" onClick={() => setAddReq(true)}><Plus size={16} /> Add input</button>}
        {can("projects.edit") && btn(["draft", "analysed", "planned", "approved"].includes(p.status), "/analyse", p.status === "draft" ? "Analyse" : "Re-analyse", Wand2)}
        {can("projects.edit") && btn(["analysed", "planned"].includes(p.status) && !p.analysis?.refining, "/plan", p.status === "planned" ? "Re-plan" : "Plan & form team", ClipboardList, p.status === "analysed" ? "primary" : "")}
        {can("projects.edit") && btn(p.status === "analysed" && !!p.analysis?.refining, "/plan?use_rules=true", "Plan now with rules", ClipboardList)}
        {can("workflow.run") && btn(p.status === "approved", "/start", "Start execution", Play, "primary")}
        {can("workflow.run") && btn(["running", "blocked"].includes(p.status), "/pause", "Pause", Pause)}
        {can("workflow.run") && btn(["paused", "blocked"].includes(p.status), "/resume", "Resume", RotateCcw, "primary")}
        {can("workflow.run") && btn(p.status === "release_blocked", "/improve", "Fix and re-check", Wrench, "primary")}
        {can("workflow.run") && btn(["running", "paused", "blocked", "approved"].includes(p.status), "/cancel", "Cancel", Square, "danger")}
        {can("projects.edit") && btn(["draft", "analysed", "planned", "cancelled", "delivered", "release_blocked"].includes(p.status), "/archive", "Archive", Archive)}
      </div>
      <ErrorBox error={err} />
      <div className="card" style={{ marginBottom: 18, display: "flex", alignItems: "center", gap: 20, flexWrap: "wrap" }}>
        <div className="stepper">
          {STEPS.map(([name], i) => (
            <div key={name} className="row" style={{ gap: 0 }}>
              <div className={`step ${i < stepIdx || p.status === "delivered" ? "done" : i === stepIdx ? "cur" : ""}`}><span className="n">{i + 1}</span>{name}</div>
              {i < STEPS.length - 1 && <span className="step-line" />}
            </div>
          ))}
        </div>
        <span className="spacer" />
        <div style={{ width: 220 }}><div className="row xs muted" style={{ marginBottom: 4 }}>Progress<span className="spacer" />{p.progress}%</div><Progress value={p.progress} /></div>
        {p.pending_approvals > 0 && <button className="btn sm" onClick={() => go("approvals")}><CheckSquare size={14} /> {p.pending_approvals} pending approval(s)</button>}
        {can("projects.edit") && !p.repository && repos.data?.repositories?.length > 0 && ["draft", "analysed", "planned"].includes(p.status) && (
          <select className="in" style={{ width: 230 }} defaultValue="" onChange={(e) => e.target.value && act("", "Link repo", { repository_id: e.target.value })} aria-label="Link repository">
            <option value="">Link a repository…</option>{repos.data.repositories.map((r: any) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
          </select>)}
      </div>
      {p.status === "approved" && <div className="alert ok" style={{ marginBottom: 16 }}>Scope approved. Start execution when ready — agents will run the plan, review and correct their work, and stop at the release gates.</div>}
      {p.status === "planned" && <div className="alert warn" style={{ marginBottom: 16 }}>Plan ready. Review the analysis, team and task graph, then approve the scope in the Approvals tab.</div>}
      <div className="tabs" role="tablist">
        {TABS.map((t) => <button key={t.k} role="tab" aria-selected={tab === t.k} className={tab === t.k ? "on" : ""} onClick={() => go(t.k)}><t.i size={15} />{t.t}</button>)}
      </div>
      {tab === "analysis" && <Analysis project={p} />}
      {tab === "team" && <Team project={p} />}
      {tab === "workspace" && <Workspace project={p} />}
      {tab === "execution" && <Execution project={p} />}
      {tab === "repository" && <Repository project={p} />}
      {tab === "results" && <Results project={p} />}
      {tab === "qa" && <QA project={p} />}
      {tab === "connections" && <Connections project={p} />}
      {tab === "approvals" && <ApprovalsList projectId={p.id} onChange={reload} />}
      {tab === "delivery" && <Delivery project={p} />}
      {addReq && (
        <Modal title="Add requirement input" onClose={() => setAddReq(false)}>
          <p className="small muted" style={{ marginBottom: 10 }}>Inputs added after scope approval create a change request — approved scope is never changed silently.</p>
          <Field label="Additional requirement or clarification"><textarea className="in" value={reqText} onChange={(e) => setReqText(e.target.value)} /></Field>
          <div className="row" style={{ marginTop: 12 }}>
            <label className="btn"><Code2 size={15} /> Upload document<input type="file" hidden onChange={async (e) => {
              const f = e.target.files?.[0]; if (!f) return; const fd = new FormData(); fd.append("file", f);
              try { await api(`/projects/${id}/uploads`, { method: "POST", body: fd }); setAddReq(false); reload(); } catch (x) { setErr((x as Error).message); }
            }} /></label>
            <span className="spacer" />
            <button className="btn primary" disabled={reqText.trim().length < 5} onClick={async () => {
              try { await api(`/projects/${id}/requirements`, { method: "POST", json: { source: "text", content: reqText } }); setReqText(""); setAddReq(false); reload(); }
              catch (x) { setErr((x as Error).message); }
            }}>Add</button>
          </div>
        </Modal>
      )}
    </>
  );
}

export default function Page() { return <Suspense><ProjectView /></Suspense>; }
