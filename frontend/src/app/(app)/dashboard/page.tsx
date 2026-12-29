"use client";
import { Activity, CheckCircle2, Clock, DollarSign, FolderKanban, Plus, Rocket, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useAuth, useShowPrices } from "@/components/AuthContext";
import { Bars, Card, Empty, ErrorBox, Loading, Progress, Ring, Status } from "@/components/ui";
import { ago, usd, useApi } from "@/lib/api";

export default function Dashboard() {
  const { me, can } = useAuth();
  const showPrices = useShowPrices();
  const { data, error, loading } = useApi<any>("/dashboard", 10000);
  if (loading && !data) return <Loading />;
  if (!data) return <ErrorBox error={error} />;
  const k = data.kpis;
  const overall = data.progress.length ? data.progress.reduce((a: number, p: any) => a + p.progress, 0) / data.progress.length : 0;
  const tiles = [
    { l: "Active projects", v: k.active_projects, sub: `${k.total_projects} total`, icon: FolderKanban, c: "#3b82f6" },
    { l: "Task success rate", v: k.task_success_rate == null ? "—" : `${k.task_success_rate}%`, sub: "completed vs blocked", icon: CheckCircle2, c: "#22c55e" },
    { l: "Avg task duration", v: k.avg_task_minutes == null ? "—" : `${k.avg_task_minutes} min`, sub: "per agent task", icon: Clock, c: "#a855f7" },
    showPrices ? { l: "Spend (30 days)", v: usd(k.spend_30d_usd), sub: "metered model & compute", icon: DollarSign, c: "#f5b700" }
      : { l: "Pricing", v: "On request", sub: "request a quote from any project", icon: DollarSign, c: "#f5b700" },
  ];
  return (
    <>
      <div className="page-h">
        <div><h1>Welcome back, {me?.name.split(" ")[0]}</h1><p>Your Autonomous Solutions Factory at a glance.</p></div>
        <span className="spacer" />
        {k.pending_approvals > 0 && <Link className="btn" href="/approvals"><ShieldAlert size={16} /> {k.pending_approvals} awaiting approval</Link>}
        {can("projects.create") && <Link className="btn primary" href="/projects/new"><Plus size={16} /> New requirement</Link>}
      </div>
      {k.total_projects === 0 && (
        <Card title="Getting started" icon={<Rocket size={16} />}>
          <div className="grid g4">
            {[
              ["1. Add your AI model key", "Agents need a model to build. Anthropic is recommended.", "/integrations"],
              ["2. Connect GitHub", "A fine-grained token limited to the repositories ASF may use.", "/integrations"],
              ["3. Invite your team", "Add colleagues and choose their roles.", "/admin"],
              ["4. Submit a requirement", "Describe what you need; ASF analyses and plans it for your approval.", "/projects/new"],
            ].map(([t, d, href]) => (
              <Link key={t} href={href} className="card" style={{ color: "inherit", boxShadow: "none" }}>
                <b>{t}</b><div className="small muted" style={{ marginTop: 6 }}>{d}</div>
              </Link>
            ))}
          </div>
        </Card>
      )}
      <div className="grid g4" style={{ marginBottom: 16, marginTop: k.total_projects === 0 ? 16 : 0 }}>
        {tiles.map((t) => (
          <div key={t.l} className="card kpi">
            <div className="ic" style={{ background: `${t.c}22`, color: t.c }}><t.icon size={22} /></div>
            <div><div className="l">{t.l}</div><div className="v">{t.v}</div><div className="xs faint">{t.sub}</div></div>
          </div>
        ))}
      </div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.4fr) minmax(0,1fr)", marginBottom: 16 }}>
        <Card title="Project progress" icon={<Activity size={16} />}>
          {!data.progress.length ? <Empty>No active projects. <Link className="gold" href="/projects/new">Submit a requirement</Link> to get started.</Empty> : (
            <div className="row" style={{ gap: 26, alignItems: "flex-start" }}>
              <div className="col" style={{ alignItems: "center" }}><Ring value={overall} size={112} /><span className="small muted">Average progress</span></div>
              <div className="col" style={{ flex: 1, gap: 12 }}>
                {data.progress.map((p: any) => (
                  <Link key={p.id} href={`/projects/${p.id}`} className="col" style={{ gap: 6 }}>
                    <div className="row"><b>{p.name}</b><span className="spacer" /><Status s={p.status} /><span className="small muted">{p.progress}%</span></div>
                    <Progress value={p.progress} />
                  </Link>
                ))}
              </div>
            </div>
          )}
        </Card>
        <Card title="Tasks completed — last 7 days">
          <Bars data={data.throughput.map((d: any) => ({ label: new Date(d.date).toLocaleDateString(undefined, { weekday: "short" }), value: d.completed }))} />
        </Card>
      </div>
      <div className="grid g2">
        <Card title="Agent activity" icon={<span className="badge b-green">Live</span>}>
          {!data.activity.length ? <Empty>Agent activity appears here once a project is executing.</Empty> :
            data.activity.map((m: any) => (
              <Link key={m.id} href={`/projects/${m.project_id}?tab=execution`} className="list-item">
                <span className="dot" style={{ background: m.level === "error" ? "#ef4444" : m.level === "warn" ? "#f97316" : "#22c55e" }} />
                <div style={{ minWidth: 0, flex: 1 }}><div className="small" style={{ overflowWrap: "anywhere" }}>{m.content.slice(0, 160)}</div>
                  <div className="xs faint">{m.project_name} · {ago(m.created_at)}</div></div>
              </Link>
            ))}
        </Card>
        <Card title="Recent deployments" icon={<Rocket size={16} />}>
          {!data.deployments.length ? <Empty>No deployments yet. Releases are deployed only after approval and verified by health checks.</Empty> :
            data.deployments.map((d: any) => (
              <Link key={d.id} href={`/projects/${d.project_id}?tab=delivery`} className="list-item">
                <div style={{ flex: 1 }}><b>{d.project_name}</b> <span className="muted small">· {d.environment} · {d.manifest?.release}</span>
                  <div className="xs faint">{d.url || "URL pending"} · {ago(d.created_at)}</div></div>
                <Status s={d.status} />
              </Link>
            ))}
        </Card>
      </div>
    </>
  );
}
