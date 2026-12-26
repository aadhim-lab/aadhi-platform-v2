"use client";
import { Card, Loading, Status } from "@/components/ui";
import { label, useApi } from "@/lib/api";

export default function AgentsPage() {
  const { data } = useApi<any>("/admin/agents");
  if (!data) return <Loading />;
  const cats: Record<string, any[]> = {};
  for (const c of data.capabilities) (cats[c.category] ||= []).push(c);
  return (<>
    <div className="page-h"><div><h1>Agent registry</h1><p>{data.agents.length} multi-skilled agents covering {data.capabilities.length} capabilities. Teams are formed per project from this registry.</p></div></div>
    <div className="grid g3" style={{ marginBottom: 16 }}>
      {data.agents.map((a: any) => (
        <div key={a.id} className="agent-node">
          <div className="row"><div className="agent-ic" style={{ background: a.color }}>{a.name.split(" ").map((w: string) => w[0]).join("").slice(0, 2)}</div>
            <div style={{ flex: 1 }}><b>{a.name}</b><div className="xs faint">v{a.version} · max {a.max_concurrency} concurrent</div></div><Status s={a.status} /></div>
          <div className="small muted">{a.description}</div>
          <div className="row" style={{ flexWrap: "wrap" }}>{a.capabilities.map((c: string) => <span key={c} className="chip">{label(c)}</span>)}</div>
        </div>
      ))}
    </div>
    <Card title="Capability catalogue">
      <div className="grid g3">
        {Object.entries(cats).map(([cat, list]) => (
          <div key={cat}><h3 style={{ marginBottom: 8 }}>{cat}</h3>
            {list.map((c) => <div key={c.key} className="list-item"><div><b className="small">{c.name}</b><div className="xs muted">{c.description}</div></div></div>)}</div>
        ))}
      </div>
    </Card>
  </>);
}
