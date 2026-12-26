"use client";
import { Database, KeyRound, Plug, Plus, Store, Trash2 } from "lucide-react";
import { FormEvent, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, Empty, ErrorBox, Field, Loading, Modal, Status } from "@/components/ui";
import { api, fmtDate, useApi } from "@/lib/api";

type FieldSpec = { key: string; label: string; secret: boolean; required: boolean; help: string; choices: string[] };
type Kind = { kind: string; label: string; group: string; guidance: string; fields: FieldSpec[] };

const GROUPS: [string, string, typeof Database][] = [
  ["data", "Databases", Database],
  ["integration", "Apps and data sync", Plug],
  ["store", "App stores and signing", Store],
];

export default function Connections({ project }: { project: any }) {
  const { can } = useAuth();
  const { data: cat } = useApi<Kind[]>("/connections/catalogue");
  const { data: conns, reload } = useApi<any[]>(`/projects/${project.id}/connections`);
  const [edit, setEdit] = useState<{ kind: Kind; existing?: any } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  if (!cat || !conns) return <Loading />;
  const manage = can("integrations.manage");

  async function act(id: string, fn: () => Promise<unknown>) {
    setErr(null); setBusy(id);
    try { await fn(); reload(); } catch (e) { setErr((e as Error).message); } finally { setBusy(null); }
  }

  return (
    <div className="col" style={{ gap: 16 }}>
      <Alert kind="info">
        Connect the systems the app you are building must use: your existing database, a OneDrive Excel workbook, document
        extraction, and your own Google Play and App Store accounts. Passwords and keys are encrypted and never shown again,
        and they are never sent to the AI agents. The agents only see each system&apos;s settings and the environment variable
        names the generated app reads them from.
      </Alert>
      <ErrorBox error={err} />
      {GROUPS.map(([g, title, Icon]) => {
        const kinds = cat.filter((k) => k.group === g);
        const mine = conns.filter((c) => c.group === g);
        return (
          <Card key={g} title={title} icon={<Icon size={16} />} actions={manage && (
            <div className="row" style={{ flexWrap: "wrap", justifyContent: "flex-end" }}>
              {kinds.map((k) => <button key={k.kind} className="btn sm" onClick={() => setEdit({ kind: k })}><Plus size={13} /> {k.label}</button>)}
              {g === "store" && !conns.some((c) => c.kind === "android_signing") && (
                <button className="btn sm blue" disabled={busy === "key"} onClick={() => act("key", () => api(`/projects/${project.id}/connections/android-upload-key`, { method: "POST" }))}>
                  <KeyRound size={13} /> Generate Android upload key</button>)}
            </div>)}>
            {!mine.length ? <Empty>Nothing connected yet.</Empty> : mine.map((c) => {
              const kind = cat.find((k) => k.kind === c.kind)!;
              return (
                <div key={c.id} className="list-item">
                  <Icon size={16} className="gold" />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div className="row"><b className="small">{c.label}{c.name !== "default" ? ` · ${c.name}` : ""}</b><Status s={c.status} /></div>
                    <div className="xs muted">{Object.entries(c.config).filter(([k]) => k !== "generated").map(([k, v]) => `${kind?.fields.find((f) => f.key === k)?.label || k}: ${v}`).join(" · ")}</div>
                    {!!c.secrets_set.length && <div className="xs faint">Stored securely: {c.secrets_set.map((s: string) => kind?.fields.find((f) => f.key === s)?.label || s).join(", ")}</div>}
                    {c.last_test?.detail && <div className={`xs ${c.last_test.ok ? "muted" : "bad"}`}>Last check {fmtDate(c.last_test.at)}: {c.last_test.detail}</div>}
                    {!!Object.keys(c.env).length && <div className="xs faint mono" style={{ marginTop: 2 }}>{Object.keys(c.env).join("  ")}</div>}
                  </div>
                  {manage && <div className="row">
                    <button className="btn sm" disabled={busy === c.id} onClick={() => act(c.id, () => api(`/projects/${project.id}/connections/${c.id}/test`, { method: "POST" }))}>{busy === c.id ? "Checking…" : "Check connection"}</button>
                    {c.kind === "android_signing" && <a className="btn sm" href={`/api/v1/projects/${project.id}/connections/${c.id}/upload-key-backup`}>Back up key</a>}
                    <button className="btn sm" onClick={() => setEdit({ kind, existing: c })}>Edit</button>
                    <button className="btn sm danger" aria-label="Remove" onClick={() => confirm(`Remove ${c.label}?`) && act(c.id, () => api(`/projects/${project.id}/connections/${c.id}`, { method: "DELETE" }))}><Trash2 size={13} /></button>
                  </div>}
                </div>);
            })}
          </Card>);
      })}
      {edit && <ConnectionForm project={project} kind={edit.kind} existing={edit.existing} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); reload(); }} />}
    </div>
  );
}

function ConnectionForm({ project, kind, existing, onClose, onSaved }: { project: any; kind: Kind; existing?: any; onClose: () => void; onSaved: () => void }) {
  const [name, setName] = useState(existing?.name || "default");
  const [vals, setVals] = useState<Record<string, string>>({ ...(existing?.config || {}) });
  const [err, setErr] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function readFile(key: string, file: File | undefined, asBase64: boolean) {
    if (!file) return;
    if (asBase64) {
      const buf = new Uint8Array(await file.arrayBuffer());
      let s = ""; buf.forEach((b) => { s += String.fromCharCode(b); });
      setVals((v) => ({ ...v, [key]: btoa(s) }));
    } else {
      const text = await file.text();
      setVals((v) => ({ ...v, [key]: text }));
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault(); setErr(null); setSaving(true);
    const config: Record<string, string> = {}; const secrets: Record<string, string> = {};
    for (const f of kind.fields) {
      const v = (vals[f.key] || "").trim();
      if (!v) continue;
      (f.secret ? secrets : config)[f.key] = v;
    }
    try {
      const saved = await api(`/projects/${project.id}/connections`, { method: "PUT", json: { kind: kind.kind, name, config, secrets } });
      await api(`/projects/${project.id}/connections/${saved.id}/test`, { method: "POST" }).catch(() => undefined);
      onSaved();
    } catch (e2) { setErr((e2 as Error).message); setSaving(false); }
  }

  return (
    <Modal title={`${existing ? "Edit" : "Connect"} ${kind.label}`} onClose={onClose}>
      <form className="col" style={{ gap: 10 }} onSubmit={submit}>
        <ErrorBox error={err} />
        {kind.group !== "store" && <Field label="Name" hint="To tell several connections of the same type apart"><input className="in" value={name} disabled={!!existing} onChange={(e) => setName(e.target.value)} /></Field>}
        {kind.fields.map((f) => {
          const isFile = /base64|json|p8/.test(f.key);
          const stored = existing?.secrets_set?.includes(f.key);
          return (
            <Field key={f.key} label={`${f.label}${f.required ? "" : " (optional)"}`} hint={f.help || (f.secret && stored ? "Stored. Leave empty to keep it." : undefined)}>
              {f.choices.length ? (
                <select className="in" value={vals[f.key] || ""} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} required={f.required && !stored}>
                  <option value="">Choose…</option>{f.choices.map((c) => <option key={c} value={c}>{c.replace(/_/g, " ")}</option>)}
                </select>
              ) : isFile ? (
                <div className="col" style={{ gap: 4 }}>
                  <input type="file" className="in" onChange={(e) => readFile(f.key, e.target.files?.[0], f.key.endsWith("base64"))} />
                  {vals[f.key] && <span className="xs muted">File loaded ({vals[f.key].length.toLocaleString()} characters)</span>}
                </div>
              ) : (
                <input className="in" type={f.secret ? "password" : "text"} autoComplete="off" value={vals[f.key] || ""}
                  required={f.required && !stored} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} />
              )}
            </Field>);
        })}
        {kind.guidance && <div className="xs faint">{kind.guidance}</div>}
        <div className="row"><span className="spacer" /><button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn primary" disabled={saving}>{saving ? "Saving and checking…" : "Save and check"}</button></div>
      </form>
    </Modal>
  );
}
