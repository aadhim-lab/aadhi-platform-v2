"use client";
import { Fragment } from "react";
import { AlertTriangle, CheckCircle2, Info, Layers, Target } from "lucide-react";
import { useShowPrices } from "@/components/AuthContext";
import { RequestQuote } from "@/components/RequestQuote";
import { Alert, Card, Empty, Progress, Ring, Status } from "@/components/ui";
import { label, usd, useApi } from "@/lib/api";

export default function Analysis({ project }: { project: any }) {
  const showPrices = useShowPrices();
  const a = project.analysis || {};
  const scope = useApi<any>(`/projects/${project.id}/scope`);
  if (!a.completeness) return <Empty>This requirement has not been analysed yet. Use <b>Analyse</b> above.</Empty>;
  const c = a.completeness;
  const est = scope.data?.plan?.estimate;
  const list = (items: any[] | undefined) => !items?.length ? <span className="muted small">Not specified</span> :
    <ul className="clean">{items.slice(0, 25).map((x, i) => <li key={i} className="small">{typeof x === "string" ? x : x.text}</li>)}</ul>;
  return (
    <div className="col" style={{ gap: 16 }}>
      {a.refining && <Alert kind="info">The AI model is refining this analysis (local open-weight model first; on CPU this can take several minutes). This page updates by itself, and you'll get a notification when it's ready. You can also plan now with the rule-based analysis.</Alert>}
      {a.engine === "rules" && !a.refining && !a.refine_skipped && <Alert kind="warn">Analysed with the built-in rule engine because no AI model is configured{a.engine_note ? ` (${a.engine_note})` : ""}. Configure a model under Integrations for deeper analysis.</Alert>}
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1fr) minmax(0,2fr)" }}>
        <Card title="Requirement completeness" icon={<Target size={16} />}>
          <div className="row" style={{ gap: 18 }}>
            <Ring value={c.score} color={c.score >= 75 ? "#22c55e" : c.score >= 50 ? "#f5b700" : "#ef4444"} />
            <div className="col" style={{ gap: 4 }}>
              <div className="small">Mode: <b>{label(a.recommended_mode)}</b></div>
              <div className="xs muted">{a.mode_rationale}</div>
              <div className="xs faint">Engine: {a.engine}</div>
            </div>
          </div>
          <p className="xs faint" style={{ marginTop: 10 }}>{c.note}</p>
          {!!c.missing_critical?.length && <div style={{ marginTop: 10 }}><Alert kind="err">Missing critical information: {c.missing_critical.join(", ")}. Scope approval will flag this.</Alert></div>}
          {!!c.missing?.length && <div className="small muted" style={{ marginTop: 10 }}>Not provided: {c.missing.join(", ")}</div>}
        </Card>
        <Card title="Summary" icon={<Info size={16} />}>
          <p style={{ lineHeight: 1.6 }}>{a.summary || a.objective}</p>
          <div className="row" style={{ flexWrap: "wrap", marginTop: 12 }}>
            {(a.domains || []).map((d: string) => <span key={d} className="badge b-purple plain">{label(d)}</span>)}
            {(a.required_capabilities || []).map((d: string) => <span key={d} className="chip">{label(d)}</span>)}
          </div>
          {est && <div className="hr" />}
          {est && <div className="row small" style={{ flexWrap: "wrap", gap: 18 }}>
            {showPrices ? <>
              <span>Estimated model cost: <b className="gold">{usd(est.cost_range_usd[0])} – {usd(est.cost_range_usd[1])}</b></span>
              <span className="muted">{est.tasks} tasks · ref. {est.model_reference}</span>
              <span className="xs faint">{est.assumptions}</span></>
            : <><span className="muted">{est.tasks} tasks planned</span><RequestQuote projectId={project.id} small /></>}</div>}
        </Card>
      </div>
      <div className="grid g3">
        <Card title="Functional requirements" icon={<CheckCircle2 size={16} />}>{list(a.functional)}</Card>
        <Card title="Non-functional">{list(a.non_functional)}</Card>
        <Card title="Security & compliance">{list(a.security)}</Card>
        <Card title="Personas">{list(a.personas)}</Card>
        <Card title="Integrations">{list(a.integrations)}</Card>
        <Card title="Infrastructure & technology">{list([...(a.infrastructure || []), ...(a.technologies || [])])}</Card>
      </div>
      <div className="grid g2">
        <Card title="Assumptions" icon={<Info size={16} />}>
          {scope.data?.assumptions?.length ? scope.data.assumptions.map((x: any) => (
            <div key={x.id} className="list-item"><Status s={x.risk} /><div className="small" style={{ flex: 1 }}>{x.text}</div><Status s={x.status === "needs_approval" ? "open" : "approved"} text={label(x.status)} /></div>
          )) : list(a.assumptions)}
        </Card>
        <Card title="Risks" icon={<AlertTriangle size={16} />}>
          {a.risks?.length ? a.risks.map((r: any, i: number) => <div key={i} className="list-item"><Status s={r.level} /><div className="small">{r.text}</div></div>) : <span className="muted small">No risks identified.</span>}
        </Card>
      </div>
      <div className="grid g2">
        <Card title="Acceptance criteria" icon={<Target size={16} />}>
          {scope.data?.criteria?.length ? scope.data.criteria.map((x: any) => (
            <div key={x.id} className="list-item"><span className="chip mono">{x.code}</span><div className="small" style={{ flex: 1 }}>{x.text}
              {x.verification && <div className="xs faint">Verification: {x.verification}</div>}</div><Status s={x.status} /></div>
          )) : list(a.acceptance_criteria)}
        </Card>
        <Card title="Architecture" icon={<Layers size={16} />}>
          <dl className="kv">{Object.entries(a.architecture || {}).map(([k, v]) => <Fragment key={k}><dt>{label(k)}</dt><dd className="small">{String(v)}</dd></Fragment>)}</dl>
          {!!scope.data?.decisions?.length && <><div className="hr" /><h3 style={{ marginBottom: 8 }}>Architecture decision records</h3>
            {scope.data.decisions.map((d: any) => <div key={d.id} className="list-item"><span className="chip mono">ADR-{String(d.number).padStart(3, "0")}</span>
              <div style={{ flex: 1 }}><b className="small">{d.title}</b><div className="xs muted">{d.decision}</div></div><Status s={d.status} /></div>)}</>}
        </Card>
      </div>
      {!!a.scope_out?.length && <Card title="Out of scope">{list(a.scope_out)}</Card>}
      <Progress value={c.score} gold />
    </div>
  );
}
