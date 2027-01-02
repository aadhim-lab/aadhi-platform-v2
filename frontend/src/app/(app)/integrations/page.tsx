"use client";
import { Bot, Cloud, GitBranch as Github, Plus, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, Empty, ErrorBox, Field, Loading, Modal, Spinner, Status } from "@/components/ui";
import { api, ago, label, useApi } from "@/lib/api";

function GitHubCard() {
  const { can } = useAuth();
  const gh = useApi<any>("/integrations/github");
  const [token, setToken] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState<{ conn: string; repos: any[] } | null>(null);
  const [sel, setSel] = useState<string[]>([]);
  async function connect(e: FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try { await api("/integrations/github", { method: "POST", json: { token } }); setToken(""); gh.reload(); } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }
  async function openPicker(conn: string) {
    setErr(null);
    try { setPicker({ conn, repos: await api(`/integrations/github/${conn}/available`) }); setSel([]); } catch (x) { setErr((x as Error).message); }
  }
  if (!gh.data) return <Loading />;
  const active = gh.data.connections.filter((c: any) => c.status === "active");
  return (
    <Card title="GitHub" icon={<Github size={16} />}>
      <ErrorBox error={err} />
      {active.map((c: any) => (
        <div key={c.id} className="list-item"><Github size={16} /><div style={{ flex: 1 }}><b>{c.account_login}</b><div className="xs faint">connected {ago(c.created_at)} · token encrypted at rest</div></div>
          {can("integrations.manage") && <><button className="btn sm" onClick={() => openPicker(c.id)}><Plus size={14} /> Add repositories</button>
            <button className="btn sm danger" onClick={() => api(`/integrations/github/${c.id}`, { method: "DELETE" }).then(gh.reload)}>Revoke</button></>}</div>
      ))}
      {can("integrations.manage") && (
        <form onSubmit={connect} className="col" style={{ marginTop: 10 }}>
          <Field label="Connect with a fine-grained personal access token" hint="Grant only the repositories ASF should work on, with Contents: read & write, Pull requests: read & write, Metadata: read and Checks: read. To build mobile apps, also grant Workflows, Actions, Secrets and Variables: read & write.">
            <input className="in" type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} placeholder="github_pat_…" />
          </Field>
          <div><button className="btn primary" disabled={busy || token.length < 20}>{busy && <Spinner />} Connect GitHub</button></div>
        </form>
      )}
      <div className="hr" />
      <h3 style={{ marginBottom: 8 }}>Repositories available to projects</h3>
      {!gh.data.repositories.length ? <Empty>No repositories added yet.</Empty> : gh.data.repositories.map((r: any) => (
        <div key={r.id} className="list-item"><div style={{ flex: 1 }}><a href={r.url} target="_blank" rel="noreferrer"><b>{r.full_name}</b></a><div className="xs faint">default {r.default_branch} · {r.private ? "private" : "public"} · push {r.permissions?.push ? "allowed" : "not allowed"}</div></div></div>
      ))}
      {picker && (
        <Modal title="Add repositories" onClose={() => setPicker(null)}>
          <div className="col" style={{ gap: 4, maxHeight: 420, overflow: "auto" }}>
            {picker.repos.map((r) => (
              <label key={r.full_name} className="row small" style={{ padding: 6 }}>
                <input type="checkbox" checked={sel.includes(r.full_name)} onChange={(e) => setSel(e.target.checked ? [...sel, r.full_name] : sel.filter((x) => x !== r.full_name))} />
                <b>{r.full_name}</b><span className="faint xs">{r.private ? "private" : "public"} · {r.permissions?.push ? "push" : "read-only"}</span>
              </label>
            ))}
          </div>
          <div className="row" style={{ marginTop: 12 }}><span className="spacer" />
            <button className="btn primary" disabled={!sel.length} onClick={async () => { try { await api(`/integrations/github/${picker.conn}/import`, { method: "POST", json: { full_names: sel } }); setPicker(null); gh.reload(); } catch (x) { setErr((x as Error).message); } }}>Add {sel.length} repositories</button></div>
        </Modal>
      )}
    </Card>
  );
}

function ModelsCard() {
  const { can } = useAuth();
  const m = useApi<any>("/integrations/models");
  const [form, setForm] = useState({ provider: "anthropic", model: "claude-opus-5-5", base_url: "", api_key: "" });
  const [msg, setMsg] = useState<{ k: "ok" | "err"; t: string } | null>(null);
  const [busy, setBusy] = useState(false);
  if (!m.data) return <Loading />;
  async function save(e: FormEvent) {
    e.preventDefault(); setBusy(true); setMsg(null);
    try {
      const mp = await api("/integrations/models", { method: "POST", json: form });
      const t = await api(`/integrations/models/${mp.id}/test`, { method: "POST" });
      setMsg(t.ok ? { k: "ok", t: `Connected to ${t.model} (${t.latency_ms} ms).` } : { k: "err", t: t.error });
      setForm({ ...form, api_key: "" }); m.reload();
    } catch (x) { setMsg({ k: "err", t: (x as Error).message }); } finally { setBusy(false); }
  }
  return (
    <Card title="AI model providers" icon={<Bot size={16} />}>
      <p className="small muted" style={{ marginBottom: 10 }}>Agents call models through a provider-neutral gateway. Your organisation's key (BYOK) takes precedence over the platform default. Keys are encrypted and never shown again.</p>
      {m.data.local?.enabled && (
        <div className="list-item" style={{ marginBottom: 8 }}><Bot size={16} /><div style={{ flex: 1 }}>
          <b>Local open-weight models (tried first)</b>
          <div className="xs faint">Code: {m.data.local.roles.code} · Review &amp; security: {m.data.local.roles.review} · Analysis &amp; docs: {m.data.local.roles.general}</div>
          <div className="xs faint">Run on the ASF server at no token cost. If a local model fails or returns invalid output, the agent falls back to your key below, then the platform default.</div></div>
          <Status s={!m.data.local.reachable ? "offline" : Object.values(m.data.local.roles).every((r: any) => m.data.local.installed.includes(r)) ? "connected" : "installing"} /></div>
      )}
      {m.data.platform_default && <div className="small" style={{ marginBottom: 8 }}>Platform default: <b>{m.data.platform_default.provider}</b> · {m.data.platform_default.model}</div>}
      {!m.data.platform_default && !m.data.tenant.length && !m.data.local?.enabled && <Alert kind="warn">{m.data.byok_required ? "Add your organisation's own model key to let agents build. Until then, requirement analysis uses the rule engine and build tasks stop with a clear blocker." : "No model is configured. Requirement analysis uses the rule engine; build tasks will stop with a clear blocker until a model is added."}</Alert>}
      {m.data.tenant.map((p: any) => (
        <div key={p.id} className="list-item"><Bot size={16} /><div style={{ flex: 1 }}><b>{label(p.provider)}</b> · {p.model} {p.is_default && <span className="badge b-gold plain">default</span>}
          <div className="xs faint">{p.api_key ? `key ${p.api_key}` : p.base_url}</div></div><Status s={p.status} />
          {can("agents.manage") && <button className="btn sm ghost" aria-label="Remove" onClick={() => api(`/integrations/models/${p.id}`, { method: "DELETE" }).then(m.reload)}><Trash2 size={14} /></button>}</div>
      ))}
      {can("agents.manage") && (
        <form onSubmit={save} className="grid g2" style={{ marginTop: 12 }}>
          <Field label="Provider"><select className="in" value={form.provider} onChange={(e) => setForm({ ...form, provider: e.target.value, model: e.target.value === "anthropic" ? "claude-opus-5-5" : e.target.value === "ollama" ? "qwen2.5-coder:7b" : "" })}>
            <option value="anthropic">Anthropic (Claude)</option><option value="openai">OpenAI</option><option value="ollama">Ollama (self-hosted)</option><option value="openai_compatible">OpenAI-compatible endpoint</option></select></Field>
          <Field label="Model"><input className="in" value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} /></Field>
          {["ollama", "openai_compatible"].includes(form.provider) && <Field label="Base URL"><input className="in" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} placeholder="http://ollama:11434" /></Field>}
          {["anthropic", "openai", "openai_compatible"].includes(form.provider) && <Field label="API key"><input className="in" type="password" autoComplete="off" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} /></Field>}
          <div style={{ gridColumn: "1/-1" }} className="row"><button className="btn primary" disabled={busy}>{busy && <Spinner />} Save & test connection</button>
            {msg && <span className={msg.k === "ok" ? "ok small" : "bad small"}>{msg.t}</span>}</div>
        </form>
      )}
    </Card>
  );
}

function CloudCard() {
  const { can } = useAuth();
  const c = useApi<any>("/integrations/cloud");
  const [f, setF] = useState({ provider: "hostinger", name: "", account_ref: "", regions: "", credentials: "" });
  const [err, setErr] = useState<string | null>(null);
  if (!c.data) return <Loading />;
  return (
    <Card title="Cloud & hosting connections" icon={<Cloud size={16} />}>
      <div className="grid g2" style={{ marginBottom: 12 }}>
        {c.data.providers.map((p: any) => <div key={p.provider} className="row small"><span className="chip" style={{ minWidth: 90 }}>{p.provider.toUpperCase()}</span><span className="muted xs">{p.support}</span></div>)}
      </div>
      <Alert kind="info">Provider support is certified per adapter. Connections are stored encrypted and scoped to your organisation; provisioning never runs without plan review and approval.</Alert>
      {c.data.connections.map((x: any) => (
        <div key={x.id} className="list-item"><Cloud size={16} /><div style={{ flex: 1 }}><b>{x.name}</b> <span className="chip">{x.provider}</span><div className="xs faint">{x.account_ref} {x.regions?.join(", ")}</div></div><Status s={x.status} />
          {can("integrations.manage") && <button className="btn sm ghost" aria-label="Remove" onClick={() => api(`/integrations/cloud/${x.id}`, { method: "DELETE" }).then(c.reload)}><Trash2 size={14} /></button>}</div>
      ))}
      {can("integrations.manage") && (
        <form className="grid g2" style={{ marginTop: 12 }} onSubmit={async (e) => { e.preventDefault(); setErr(null);
          try { await api("/integrations/cloud", { method: "POST", json: { ...f, regions: f.regions.split(",").map((s) => s.trim()).filter(Boolean) } }); setF({ ...f, name: "", credentials: "" }); c.reload(); } catch (x) { setErr((x as Error).message); } }}>
          <Field label="Provider"><select className="in" value={f.provider} onChange={(e) => setF({ ...f, provider: e.target.value })}>{["hostinger", "vps", "aws", "azure", "gcp", "oci", "cloudflare"].map((p) => <option key={p}>{p}</option>)}</select></Field>
          <Field label="Name"><input className="in" required value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Account / subscription / project"><input className="in" value={f.account_ref} onChange={(e) => setF({ ...f, account_ref: e.target.value })} /></Field>
          <Field label="Allowed regions" hint="comma separated"><input className="in" value={f.regions} onChange={(e) => setF({ ...f, regions: e.target.value })} /></Field>
          <div style={{ gridColumn: "1/-1" }}><Field label="Credentials" hint="Prefer short-lived / federated credentials. Stored encrypted; never shown again."><textarea className="in" style={{ minHeight: 70 }} value={f.credentials} onChange={(e) => setF({ ...f, credentials: e.target.value })} /></Field></div>
          <div><button className="btn primary">Add connection</button></div><ErrorBox error={err} />
        </form>
      )}
    </Card>
  );
}

export default function IntegrationsPage() {
  return (<>
    <div className="page-h"><div><h1>Integrations</h1><p>Connections are permissioned, observable and revocable. Git publication and cloud deployment are separate permissions.</p></div></div>
    <div className="grid g2" style={{ alignItems: "start" }}><div className="col" style={{ gap: 16 }}><GitHubCard /><CloudCard /></div><ModelsCard /></div>
  </>);
}
