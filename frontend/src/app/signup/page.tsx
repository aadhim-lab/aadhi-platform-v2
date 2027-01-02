"use client";
import Link from "next/link";
import { FormEvent, useEffect, useState } from "react";
import { AuthLayout } from "@/components/AuthLayout";
import { Alert, ErrorBox, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

type AuthConfig = { signup_enabled: boolean; email_verification: boolean; trial: { max_projects: number; max_users: number } };

export default function SignupPage() {
  const [cfg, setCfg] = useState<AuthConfig | null>(null);
  const [f, setF] = useState({ name: "", organisation: "", email: "", password: "", website: "" });
  const [terms, setTerms] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);
  useEffect(() => { api<AuthConfig>("/auth/config").then(setCfg).catch(() => setCfg(null)); }, []);
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      const r = await api<{ verification_required?: boolean; email?: string }>("/auth/register", {
        method: "POST", json: { ...f, website: f.website || undefined, accept_terms: terms },
      });
      if (r.verification_required) setSentTo(r.email || f.email);
      else window.location.href = "/dashboard?welcome=1";
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }

  let body;
  if (sentTo) {
    body = (
      <div className="col" style={{ gap: 14 }}>
        <h1>Check your email</h1>
        <p className="muted">We sent a confirmation link to <b>{sentTo}</b>. Open it to activate your account. The link expires in 48 hours.</p>
        <p className="small faint">Didn&apos;t get it? Check spam, or go to <Link href="/login" className="gold">sign in</Link> to send a new link.</p>
      </div>
    );
  } else if (cfg && !cfg.signup_enabled) {
    body = (
      <div className="col" style={{ gap: 14 }}>
        <h1>Sign-up is by invitation</h1>
        <p className="muted">New accounts are currently created by an administrator. If you already have one, <Link href="/login" className="gold">sign in</Link>.</p>
      </div>
    );
  } else {
    body = (
      <form onSubmit={submit} className="col" style={{ gap: 14 }}>
        <div><h1>Create your free account</h1><p className="muted small">Start a trial organisation. No card required.</p></div>
        <ErrorBox error={err} />
        <label className="f">Your name<input className="in" required autoComplete="name" maxLength={200} value={f.name} onChange={set("name")} /></label>
        <label className="f">Organisation<input className="in" required minLength={2} maxLength={200} autoComplete="organization" value={f.organisation} onChange={set("organisation")} /></label>
        <label className="f">Work email<input className="in" type="email" required autoComplete="email" value={f.email} onChange={set("email")} /></label>
        <label className="f">Password <span className="hint">12+ characters, upper and lower case, and a number</span>
          <input className="in" type="password" required minLength={12} autoComplete="new-password" value={f.password} onChange={set("password")} />
        </label>
        {/* honeypot: hidden from people, filled by bots */}
        <input type="text" name="website" tabIndex={-1} autoComplete="off" value={f.website} onChange={set("website")}
          style={{ position: "absolute", left: "-10000px", width: 1, height: 1, opacity: 0 }} aria-hidden />
        <label className="row small" style={{ gap: 8, alignItems: "flex-start" }}>
          <input type="checkbox" checked={terms} onChange={(e) => setTerms(e.target.checked)} required style={{ marginTop: 3 }} />
          <span className="muted">I agree to the <Link href="/terms" target="_blank" className="gold">terms of use</Link> and <Link href="/privacy" target="_blank" className="gold">privacy notice</Link>.</span>
        </label>
        <button className="btn primary" disabled={busy || !terms} type="submit">{busy && <Spinner />} Create account</button>
        {cfg && <Alert kind="info">The trial includes up to {cfg.trial.max_projects} projects and {cfg.trial.max_users} team members. Agents use your own AI model key, which you add after sign-up.</Alert>}
        <p className="small muted">Already have an account? <Link href="/login" className="gold">Sign in</Link></p>
      </form>
    );
  }
  return (
    <AuthLayout>
      <div className="col" style={{ width: "min(420px, 100%)", gap: 18 }}>
        {body}
      </div>
    </AuthLayout>
  );
}
