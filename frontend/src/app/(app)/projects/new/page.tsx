"use client";
import { FileUp, GitBranch, Link2, Sparkles, Trash2, Wand2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { FormEvent, useRef, useState } from "react";
import { useShowPrices } from "@/components/AuthContext";
import { Alert, Card, ErrorBox, Field, Spinner } from "@/components/ui";
import { api, useApi } from "@/lib/api";

const KINDS = [
  { v: "new_product", t: "New product", d: "Build a new application, platform or website." },
  { v: "enhancement", t: "Enhance existing product", d: "Add or change features in a connected repository." },
  { v: "defect", t: "Fix a defect", d: "Reproduce, diagnose and fix a reported problem." },
  { v: "new_domain", t: "New domain", d: "A solution in a domain that needs new capabilities." },
];

export default function NewRequirement() {
  const router = useRouter();
  const repos = useApi<any>("/integrations/github");
  const [name, setName] = useState("");
  const [kind, setKind] = useState("new_product");
  const [req, setReq] = useState("");
  const [urls, setUrls] = useState<string[]>([]);
  const [url, setUrl] = useState("");
  const [repo, setRepo] = useState("");
  const showPrices = useShowPrices();
  const [budget, setBudget] = useState(50);
  const [files, setFiles] = useState<File[]>([]);
  const [over, setOver] = useState(false);
  const [busy, setBusy] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const idem = useRef(crypto.randomUUID());

  async function submit(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    if ((kind === "enhancement" || kind === "defect") && !repo) { setErr("Select the repository to enhance or fix (connect GitHub under Integrations)."); return; }
    try {
      setBusy("Creating project");
      const p = await api("/projects", { method: "POST", headers: { "Idempotency-Key": idem.current },
        json: { name, kind, requirement: req, urls, repository_id: repo || null, budget_usd: budget } });
      for (const f of files) {
        setBusy(`Uploading ${f.name}`);
        const fd = new FormData(); fd.append("file", f);
        await api(`/projects/${p.id}/uploads`, { method: "POST", body: fd });
      }
      setBusy("Analysing requirement");
      await api(`/projects/${p.id}/analyse`, { method: "POST" });
      router.push(`/projects/${p.id}?tab=analysis`);
    } catch (e) { setErr((e as Error).message); setBusy(""); }
  }

  return (
    <form onSubmit={submit}>
      <div className="page-h"><div><h1>New requirement</h1><p>Describe what you need. ASF analyses it, plans the work and forms the right team — you approve before anything runs.</p></div></div>
      <div className="grid" style={{ gridTemplateColumns: "minmax(0,1.6fr) minmax(0,1fr)" }}>
        <div className="col" style={{ gap: 16 }}>
          <Card title="What do you need?" icon={<Sparkles size={16} className="gold" />}>
            <div className="col" style={{ gap: 14 }}>
              <div className="grid g2" style={{ gap: 10 }}>
                {KINDS.map((k) => (
                  <button type="button" key={k.v} onClick={() => setKind(k.v)} className="card" style={{ textAlign: "left", cursor: "pointer", padding: 12, borderColor: kind === k.v ? "var(--gold)" : undefined, boxShadow: kind === k.v ? "0 0 0 1px var(--gold)" : undefined, color: "inherit", font: "inherit" }}>
                    <b>{k.t}</b><div className="small muted">{k.d}</div>
                  </button>
                ))}
              </div>
              <Field label="Project name"><input className="in" required minLength={2} maxLength={200} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Sales CRM for field teams" /></Field>
              <Field label="Requirement" hint="Objectives, users, features, constraints, integrations, security/compliance, hosting and acceptance criteria. More detail raises the completeness score.">
                <textarea className="in" style={{ minHeight: 240 }} value={req} onChange={(e) => setReq(e.target.value)}
                  placeholder="Build an e-commerce platform with AI product recommendations, secure payments (Razorpay) and English/Spanish support. Customers browse, add to cart and check out; admins manage catalogue and orders. Must load in under 2s, 99.9% uptime, GDPR compliant. Deploy to our VPS with Docker." />
              </Field>
            </div>
          </Card>
          <Card title="Documents & references" icon={<FileUp size={16} />}>
            <div className={`drop ${over ? "over" : ""}`} onClick={() => fileRef.current?.click()} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
              onDrop={(e) => { e.preventDefault(); setOver(false); setFiles([...files, ...Array.from(e.dataTransfer.files)]); }}>
              Drop PDF, DOCX, XLSX, PPTX, images or text files here, or click to browse (max 25 MB each)
              <input ref={fileRef} type="file" multiple hidden onChange={(e) => setFiles([...files, ...Array.from(e.target.files || [])])}
                accept=".pdf,.docx,.xlsx,.pptx,.txt,.md,.csv,.json,.yaml,.yml,.png,.jpg,.jpeg,.webp,.gif,.xml,.html,.sql" />
            </div>
            {files.map((f, i) => (
              <div key={i} className="row small" style={{ marginTop: 8 }}><span className="chip">{f.name}</span><span className="faint">{(f.size / 1024).toFixed(0)} KB</span>
                <button type="button" className="btn ghost sm" onClick={() => setFiles(files.filter((_, j) => j !== i))} aria-label="Remove"><Trash2 size={14} /></button></div>
            ))}
            <div className="hr" />
            <Field label="Reference URLs" hint="Existing websites, design references, API docs">
              <div className="row"><input className="in" type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" />
                <button type="button" className="btn" onClick={() => { if (/^https?:\/\//.test(url)) { setUrls([...urls, url]); setUrl(""); } }}><Link2 size={15} /> Add</button></div>
            </Field>
            <div className="row" style={{ flexWrap: "wrap", marginTop: 8 }}>{urls.map((u) => <span key={u} className="chip">{u}</span>)}</div>
          </Card>
        </div>
        <div className="col" style={{ gap: 16 }}>
          <Card title="Repository" icon={<GitBranch size={16} />}>
            <Field label="Target repository" hint={kind === "new_product" ? "Optional — ASF publishes a feature branch + pull request here." : "Required — the system ASF will inspect and change."}>
              <select className="in" value={repo} onChange={(e) => setRepo(e.target.value)}>
                <option value="">No repository</option>
                {repos.data?.repositories?.map((r: any) => <option key={r.id} value={r.id}>{r.full_name}</option>)}
              </select>
            </Field>
            {!repos.data?.repositories?.length && <p className="small muted" style={{ marginTop: 8 }}>No repositories connected. <Link className="gold" href="/integrations">Connect GitHub</Link>.</p>}
          </Card>
          {showPrices && <Card title="Budget">
            <Field label="Project spending cap (USD)" hint="Execution pauses and asks for approval when the cap is reached.">
              <input className="in" type="number" min={1} max={100000} value={budget} onChange={(e) => setBudget(Number(e.target.value))} />
            </Field>
          </Card>}
          <Alert kind="info">Nothing is built, pushed or deployed until you approve the scope. Production deployment always needs a separate approval.</Alert>
          <ErrorBox error={err} />
          <button className="btn primary" type="submit" disabled={!!busy || name.length < 2 || (req.trim().length < 20 && !files.length)}>
            {busy ? <><Spinner /> {busy}…</> : <><Wand2 size={16} /> Analyse requirement</>}
          </button>
        </div>
      </div>
    </form>
  );
}
