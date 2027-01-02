"use client";
import { Building2, DollarSign, MessageSquareQuote, FileClock, KeyRound, ScrollText, Users } from "lucide-react";
import { FormEvent, Suspense, useState } from "react";
import { useSearchParams } from "next/navigation";
import { useAuth, useShowPrices } from "@/components/AuthContext";
import { PricingPlans } from "@/components/PricingPlans";
import { RequestQuote } from "@/components/RequestQuote";
import { Alert, Bars, Card, Empty, ErrorBox, Field, Loading, Status } from "@/components/ui";
import { api, fmtDate, label, usd, useApi } from "@/lib/api";

function UsersTab() {
  const { me } = useAuth();
  const users = useApi<any[]>("/admin/users");
  const roles = useApi<any[]>("/admin/roles");
  const [f, setF] = useState({ email: "", name: "", role: "developer" });
  const [secret, setSecret] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  async function invite(e: FormEvent) {
    e.preventDefault(); setErr(null); setSecret(null);
    try { const u = await api("/admin/users", { method: "POST", json: f }); setSecret(`${u.email} — temporary password: ${u.temporary_password}`); setF({ email: "", name: "", role: "developer" }); users.reload(); }
    catch (x) { setErr((x as Error).message); }
  }
  async function patch(id: string, json: any) { setErr(null); try { await api(`/admin/users/${id}`, { method: "PATCH", json }); users.reload(); } catch (x) { setErr((x as Error).message); } }
  async function reset(id: string) { try { const r = await api(`/admin/users/${id}/reset-password`, { method: "POST" }); setSecret(`Temporary password: ${r.temporary_password}`); } catch (x) { setErr((x as Error).message); } }
  const tenantRoles = roles.data?.filter((r) => r.scope === "tenant" || me?.permissions.includes("platform.manage")) || [];
  return (
    <div className="col" style={{ gap: 16 }}>
      <ErrorBox error={err} />
      {secret && <Alert kind="ok">{secret}. Share it securely — it is shown only once and the user should change it after first sign-in.</Alert>}
      <Card title="Invite user" icon={<Users size={16} />}>
        <form className="grid g4" onSubmit={invite}>
          <Field label="Email"><input className="in" type="email" required value={f.email} onChange={(e) => setF({ ...f, email: e.target.value })} /></Field>
          <Field label="Name"><input className="in" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Role"><select className="in" value={f.role} onChange={(e) => setF({ ...f, role: e.target.value })}>{tenantRoles.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</select></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary">Create user</button></div>
        </form>
      </Card>
      <Card title="Users">
        {!users.data ? <Loading /> : <table className="table"><thead><tr><th>User</th><th>Role</th><th>MFA</th><th>Last sign-in</th><th>Status</th><th /></tr></thead><tbody>
          {users.data.map((u) => <tr key={u.id}><td><b className="small">{u.name}</b><div className="xs muted">{u.email}</div></td>
            <td><select className="in" style={{ width: 210 }} value={u.role} disabled={u.id === me?.id} onChange={(e) => patch(u.id, { role: e.target.value })}>{roles.data?.map((r) => <option key={r.key} value={r.key}>{r.name}</option>)}</select></td>
            <td>{u.mfa_enabled ? <span className="badge b-green">On</span> : <span className="badge">Off</span>}</td><td className="small muted">{fmtDate(u.last_login_at)}</td>
            <td><Status s={u.is_active ? "active" : "revoked"} text={u.is_active ? "Active" : "Disabled"} /></td>
            <td className="row">{u.id !== me?.id && <><button className="btn sm" onClick={() => patch(u.id, { is_active: !u.is_active })}>{u.is_active ? "Disable" : "Enable"}</button><button className="btn sm" onClick={() => reset(u.id)}><KeyRound size={13} /></button></>}</td></tr>)}
        </tbody></table>}
      </Card>
      <Card title="Roles & permissions">
        <table className="table"><thead><tr><th>Role</th><th>Scope</th><th>Permissions</th></tr></thead><tbody>
          {roles.data?.map((r) => <tr key={r.key}><td className="small"><b>{r.name}</b></td><td><span className="chip">{r.scope}</span></td><td className="xs muted">{r.permissions.join(" · ")}</td></tr>)}</tbody></table>
      </Card>
    </div>
  );
}

function OrgTab() {
  const { can } = useAuth();
  const t = useApi<any>("/admin/tenant");
  const pol = useApi<any[]>("/admin/policies");
  const showPrices = useShowPrices();
  const [err, setErr] = useState<string | null>(null);
  if (!t.data) return <Loading />;
  return (
    <div className="col" style={{ gap: 16 }}>
      <ErrorBox error={err} />
      <Card title="Organisation" icon={<Building2 size={16} />}>
        <form className="grid g4" onSubmit={async (e) => { e.preventDefault(); const fd = new FormData(e.currentTarget);
          try { await api("/admin/tenant", { method: "PATCH", json: { ...(showPrices ? { monthly_budget_usd: Number(fd.get("b")) } : {}), max_concurrent_tasks: Number(fd.get("c")) } }); t.reload(); } catch (x) { setErr((x as Error).message); } }}>
          <Field label="Name"><input className="in" disabled value={t.data.name} /></Field>
          {showPrices && <Field label="Monthly budget (USD)"><input className="in" name="b" type="number" min={0} defaultValue={t.data.monthly_budget_usd} disabled={!can("tenant.manage")} /></Field>}
          <Field label="Max concurrent agent tasks"><input className="in" name="c" type="number" min={1} max={64} defaultValue={t.data.max_concurrent_tasks} disabled={!can("tenant.manage")} /></Field>
          <div style={{ alignSelf: "end" }}>{can("tenant.manage") && <button className="btn primary">Save</button>}</div>
        </form>
      </Card>
      <Card title="Policies">
        {pol.data?.map((p) => <div key={p.id} className="list-item"><div style={{ flex: 1 }}><span className="mono small gold">{p.key}</span><div className="xs muted">{p.description}</div></div><code className="chip">{JSON.stringify(p.value)}</code></div>)}
      </Card>
    </div>
  );
}

function UsageTab() {
  const u = useApi<any>("/admin/usage?days=30");
  const showPrices = useShowPrices();
  if (!u.data) return <Loading />;
  if (!showPrices) return (
    <div className="col" style={{ gap: 16 }}>
      <Card title="Plans and pricing" icon={<MessageSquareQuote size={16} />}>
        <p className="small muted" style={{ marginTop: 0, marginBottom: 22 }}>Every plan is quoted for your organisation. Pick the one that fits and we will reply within one business day, by email and under Quotes.</p>
        <PricingPlans action={(plan) => <RequestQuote topic={plan} block />} />
      </Card>
      <div className="grid g3">
        {u.data.by_kind.map((k: any) => <div key={k.kind} className="card kpi"><div><div className="l">{label(k.kind)}</div><div className="v">{Math.round(k.quantity).toLocaleString()}</div><div className="xs faint">last 30 days</div></div></div>)}
      </div>
      <Card title="Activity by project">{!u.data.by_project.length ? <Empty>No usage yet.</Empty> : u.data.by_project.map((p: any) => <div key={p.project} className="list-item"><span style={{ flex: 1 }}>{p.project}</span></div>)}</Card>
    </div>
  );
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="grid g3">
        <div className="card kpi"><div className="ic" style={{ background: "#f5b70022", color: "#f5b700" }}><DollarSign /></div><div><div className="l">Spend (30 days)</div><div className="v">{usd(u.data.total_usd)}</div><div className="xs faint">budget {usd(u.data.monthly_budget_usd)} / month</div></div></div>
        {u.data.by_kind.map((k: any) => <div key={k.kind} className="card kpi"><div><div className="l">{label(k.kind)}</div><div className="v">{Math.round(k.quantity).toLocaleString()}</div><div className="xs faint">{usd(k.cost_usd)}</div></div></div>)}
      </div>
      <Card title="Daily spend"><Bars color="#f5b700" data={u.data.daily.map((d: any) => ({ label: d.date.slice(5), value: d.cost_usd }))} /></Card>
      <Card title="By project">{!u.data.by_project.length ? <Empty>No usage yet.</Empty> : u.data.by_project.map((p: any) => <div key={p.project} className="list-item"><span style={{ flex: 1 }}>{p.project}</span><b>{usd(p.cost_usd)}</b></div>)}</Card>
      <p className="xs faint">{u.data.note}</p>
    </div>
  );
}

function AuditTab() {
  const [action, setAction] = useState("");
  const a = useApi<any[]>(`/admin/audit?limit=300${action ? `&action=${encodeURIComponent(action)}` : ""}`);
  return (
    <Card title="Audit trail" icon={<ScrollText size={16} />} actions={<input className="in" style={{ width: 240 }} placeholder="Filter by action prefix…" value={action} onChange={(e) => setAction(e.target.value)} />}>
      {!a.data ? <Loading /> : <table className="table"><thead><tr><th>When</th><th>Action</th><th>Actor</th><th>Resource</th><th>IP</th><th>Details</th></tr></thead><tbody>
        {a.data.map((e) => <tr key={e.id}><td className="small muted">{fmtDate(e.created_at)}</td><td className="mono xs gold">{e.action}</td><td className="small">{e.actor_label}</td>
          <td className="xs">{e.resource_type} <span className="faint mono">{e.resource_id?.slice(0, 10)}</span></td><td className="xs faint">{e.ip}</td><td className="xs muted mono" style={{ maxWidth: 320, overflowWrap: "anywhere" }}>{Object.keys(e.data || {}).length ? JSON.stringify(e.data).slice(0, 200) : ""}</td></tr>)}
      </tbody></table>}
    </Card>
  );
}

function TenantsTab() {
  const t = useApi<any[]>("/admin/tenants");
  const [f, setF] = useState({ name: "", owner_email: "", owner_name: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  return (
    <div className="col" style={{ gap: 16 }}>
      <ErrorBox error={err} />{msg && <Alert kind="ok">{msg}</Alert>}
      <Card title="Create organisation">
        <form className="grid g4" onSubmit={async (e) => { e.preventDefault(); setErr(null);
          try { const r = await api("/admin/tenants", { method: "POST", json: f }); setMsg(`${r.name} created. Owner ${r.owner_email}, temporary password: ${r.temporary_password}`); t.reload(); } catch (x) { setErr((x as Error).message); } }}>
          <Field label="Organisation"><input className="in" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Owner email"><input className="in" type="email" required value={f.owner_email} onChange={(e) => setF({ ...f, owner_email: e.target.value })} /></Field>
          <Field label="Owner name"><input className="in" required value={f.owner_name} onChange={(e) => setF({ ...f, owner_name: e.target.value })} /></Field>
          <div style={{ alignSelf: "end" }}><button className="btn primary">Create</button></div>
        </form>
      </Card>
      <Card title="Organisations">{!t.data ? <Loading /> : <table className="table"><thead><tr><th>Name</th><th>Plan</th><th>Users</th><th>Projects</th><th>Status</th><th>Created</th></tr></thead><tbody>
        {t.data.map((x) => <tr key={x.id}><td><b>{x.name}</b><div className="xs faint">{x.slug}</div></td><td>{x.plan}</td><td>{x.users}</td><td>{x.projects}</td><td><Status s={x.status} /></td><td className="small muted">{fmtDate(x.created_at)}</td></tr>)}</tbody></table>}</Card>
    </div>
  );
}

function QuotesTab() {
  const { me } = useAuth();
  const q = useApi<any[]>("/quotes");
  const [reply, setReply] = useState<Record<string, string>>({});
  const [err, setErr] = useState<string | null>(null);
  const answers = me?.role === "platform_owner" || me?.role === "platform_super_admin";
  async function send(id: string, status: string) {
    setErr(null);
    try { await api(`/quotes/${id}`, { method: "PATCH", json: { status, reply: reply[id] ?? "" } }); q.reload(); }
    catch (x) { setErr((x as Error).message); }
  }
  if (!q.data) return <Loading />;
  return (
    <div className="col" style={{ gap: 16 }}>
      <ErrorBox error={err} />
      {!answers && <Card><div className="row" style={{ flexWrap: "wrap" }}><span className="small" style={{ flex: 1 }}>Need pricing for a plan or a project? Ask us and we will reply with a quote.</span><RequestQuote topic="plan" /></div></Card>}
      <Card title="Quote requests" icon={<MessageSquareQuote size={16} />}>
        {!q.data.length ? <Empty>No quote requests yet.</Empty> : q.data.map((x) => (
          <div key={x.id} className="list-item" style={{ display: "block" }}>
            <div className="row" style={{ flexWrap: "wrap" }}>
              <b>{x.project_name || label(x.topic)}</b>{answers && <span className="chip">{x.organisation}</span>}<Status s={x.status} /><span className="spacer" />
              <span className="xs faint">{fmtDate(x.created_at)}{answers ? ` · ${x.contact_email}` : ""}</span>
            </div>
            {x.message && <p className="small" style={{ margin: "6px 0", whiteSpace: "pre-wrap" }}>{x.message}</p>}
            {x.reply && <Alert kind="ok"><span style={{ whiteSpace: "pre-wrap" }}>{x.reply}</span></Alert>}
            {answers && x.status !== "closed" && <div className="col" style={{ gap: 8, marginTop: 8 }}>
              <textarea className="in" rows={3} placeholder="Your quote or reply (emailed to the customer)" value={reply[x.id] ?? x.reply ?? ""}
                onChange={(e) => setReply({ ...reply, [x.id]: e.target.value })} />
              <div className="row" style={{ gap: 8 }}>
                <button className="btn sm primary" disabled={!(reply[x.id] ?? "").trim()} onClick={() => send(x.id, "quoted")}>Send quote</button>
                <button className="btn sm" onClick={() => send(x.id, "closed")}>Close</button>
              </div></div>}
          </div>))}
      </Card>
    </div>
  );
}

function Admin() {
  const { can } = useAuth();
  const initial = useSearchParams().get("tab");
  const tabs = [
    { k: "users", t: "Users & roles", i: Users, show: can("users.manage") },
    { k: "org", t: "Organisation & policies", i: Building2, show: true },
    { k: "usage", t: "Usage & billing", i: DollarSign, show: can("billing.view") },
    { k: "quotes", t: "Quotes", i: MessageSquareQuote, show: true },
    { k: "audit", t: "Audit log", i: FileClock, show: can("audit.view") },
    { k: "tenants", t: "Tenants", i: Building2, show: can("platform.manage") },
  ].filter((x) => x.show);
  const [tab, setTab] = useState(tabs.some((t) => t.k === initial) ? initial! : tabs[0]?.k || "org");
  return (<>
    <div className="page-h"><div><h1>Administration</h1><p>Users, roles, policies, usage and the audit trail for your organisation.</p></div></div>
    <div className="tabs">{tabs.map((t) => <button key={t.k} className={tab === t.k ? "on" : ""} onClick={() => setTab(t.k)}><t.i size={15} />{t.t}</button>)}</div>
    {tab === "users" && <UsersTab />}{tab === "org" && <OrgTab />}{tab === "usage" && <UsageTab />}{tab === "audit" && <AuditTab />}{tab === "quotes" && <QuotesTab />}{tab === "tenants" && <TenantsTab />}
  </>);
}

export default function AdminPage() { return <Suspense><Admin /></Suspense>; }
