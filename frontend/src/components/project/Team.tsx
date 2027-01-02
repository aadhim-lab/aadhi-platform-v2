"use client";
import { useShowPrices } from "@/components/AuthContext";
import { Card, Empty, Loading, Status } from "@/components/ui";
import { label, usd, useApi } from "@/lib/api";

export default function Team({ project }: { project: any }) {
  const showPrices = useShowPrices();
  const { data } = useApi<any[]>(`/projects/${project.id}/team`, project.status === "running" ? 5000 : 0);
  if (!data) return <Loading />;
  if (!data.length) return <Empty>The team is formed when the plan is created.</Empty>;
  const orch = data.find((a) => a.agent.key === "orchestrator");
  const rest = data.filter((a) => a.agent.key !== "orchestrator");
  const node = (a: any) => (
    <div key={a.id} className="agent-node" style={{ borderColor: a.state === "working" ? a.agent.color : undefined }}>
      <div className="row">
        <div className="agent-ic" style={{ background: a.agent.color }}>{a.agent.name.split(" ").map((w: string) => w[0]).join("").slice(0, 2)}</div>
        <div style={{ minWidth: 0, flex: 1 }}><b>{a.agent.name}</b><div className="xs muted">{a.capabilities.map(label).join(" · ")}</div></div>
        <Status s={a.state === "working" ? "running" : a.state === "waiting" ? "pending" : a.state} text={label(a.state)} />
      </div>
      <div className="xs muted">{a.rationale}</div>
      <div className="col" style={{ gap: 4 }}>
        {a.tasks.map((t: any) => <div key={t.id} className="row xs"><span className="chip mono">{t.key}</span><span style={{ flex: 1 }}>{t.title}</span><Status s={t.status} /></div>)}
      </div>
      {showPrices && <div className="xs faint">Cost so far: {usd(a.cost_usd)}</div>}
    </div>
  );
  return (
    <div className="col" style={{ gap: 16 }}>
      <Card title={`Autonomous team — ${data.length} agents`}>
        <p className="small muted" style={{ marginBottom: 14 }}>Agents were selected from the capability registry to cover exactly the capabilities this requirement needs. No placeholder agents are created.</p>
        {orch && <div style={{ maxWidth: 520, margin: "0 auto 18px" }}>{node(orch)}</div>}
        <div className="grid g3">{rest.map(node)}</div>
      </Card>
    </div>
  );
}
