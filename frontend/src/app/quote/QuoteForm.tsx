"use client";
import { CheckCircle2, Send } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { FormEvent, useState } from "react";
import { PLANS } from "@/components/PricingPlans";
import { Alert, Field, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

export default function QuoteForm() {
  const initial = useSearchParams().get("plan") || "plan";
  const [f, setF] = useState({ name: "", email: "", company: "", plan: PLANS.some((p) => p.key === initial) ? initial : "plan", message: "", website: "" });
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try { await api("/public/quotes", { method: "POST", json: f }); setDone(true); }
    catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }

  if (done) return (
    <div className="quote-card" style={{ textAlign: "center" }}>
      <CheckCircle2 size={40} className="ok" />
      <h3 style={{ margin: "12px 0 6px" }}>Request received</h3>
      <p className="muted" style={{ margin: 0 }}>Thanks, {f.name.split(" ")[0]}. Our team will email <b>{f.email}</b> with your quote, usually within one business day.</p>
    </div>
  );
  return (
    <form className="quote-card col" style={{ gap: 14 }} onSubmit={submit}>
      <Field label="Your name"><input className="in" required minLength={2} maxLength={200} value={f.name} onChange={set("name")} autoComplete="name" /></Field>
      <Field label="Work email"><input className="in" required type="email" maxLength={254} value={f.email} onChange={set("email")} autoComplete="email" /></Field>
      <Field label="Company (optional)"><input className="in" maxLength={200} value={f.company} onChange={set("company")} autoComplete="organization" /></Field>
      <Field label="Plan you are interested in">
        <select className="in" value={f.plan} onChange={set("plan")}>
          {PLANS.map((p) => <option key={p.key} value={p.key}>{p.name}: {p.tagline}</option>)}
          <option value="plan">Not sure yet, help me choose</option>
        </select>
      </Field>
      <Field label="What do you want to build? (optional)">
        <textarea className="in" rows={5} maxLength={4000} value={f.message} onChange={set("message")}
          placeholder="For example: a customer portal and an Android app, about 40 users, launch in March" />
      </Field>
      <div className="hp" aria-hidden="true"><label>Website<input tabIndex={-1} autoComplete="off" value={f.website} onChange={set("website")} /></label></div>
      {err && <Alert kind="err">{err}</Alert>}
      <button className="btn primary lg" disabled={busy}>{busy ? <><Spinner /> Sending…</> : <><Send size={16} /> Get my quote</>}</button>
      <p className="xs faint" style={{ margin: 0 }}>We only use your details to reply to this request. Prefer email? Write to <a className="gold" href="mailto:admin@intelliaadhi.io">admin@intelliaadhi.io</a>.</p>
    </form>
  );
}
