"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useEffect, useState } from "react";
import { AuthLayout } from "@/components/AuthLayout";
import { LogoMark } from "@/components/Logo";
import { Alert, ErrorBox, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

type AuthConfig = { signup_enabled: boolean; email_verification: boolean };

function LoginForm() {
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [otp, setOtp] = useState("");
  const [needOtp, setNeedOtp] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [unverified, setUnverified] = useState(false);
  const [resent, setResent] = useState(false);
  const [cfg, setCfg] = useState<AuthConfig | null>(null);
  useEffect(() => { api<AuthConfig>("/auth/config").then(setCfg).catch(() => setCfg(null)); }, []);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api("/auth/login", { method: "POST", json: { email, password, otp: otp || undefined } });
      const next = params.get("next");
      window.location.href = next && next.startsWith("/") && !next.startsWith("//") ? next : "/dashboard";
    } catch (e) {
      const m = (e as Error).message;
      if (m === "mfa_required") { setNeedOtp(true); setErr(null); }
      else if (m === "email_not_verified") { setUnverified(true); setErr(null); }
      else setErr(m);
    } finally { setBusy(false); }
  }

  async function resend() {
    await api("/auth/resend-verification", { method: "POST", json: { email } }).catch(() => undefined);
    setResent(true);
  }

  return (
    <form onSubmit={submit} className="col" style={{ width: "min(400px, 100%)", gap: 16 }}>
      <div className="row"><LogoMark size={40} /><div><h1>Sign in to ASF</h1><p className="muted small">Autonomous Solutions Factory</p></div></div>
      {params.get("verified") === "1" && <Alert kind="ok">Email confirmed. Sign in to continue.</Alert>}
      <ErrorBox error={err} />
      {unverified && (
        <Alert kind="warn">
          Confirm your email first: we sent a link to <b>{email}</b>.{" "}
          {resent ? "A new link is on its way." : <button type="button" className="linkbtn" onClick={resend}>Send a new link</button>}
        </Alert>
      )}
      <label className="f">Work email<input className="in" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
      <label className="f">Password<input className="in" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      {needOtp && <label className="f">Authenticator code<input className="in" inputMode="numeric" autoComplete="one-time-code" autoFocus required value={otp} onChange={(e) => setOtp(e.target.value)} /></label>}
      <button className="btn primary" disabled={busy} type="submit">{busy && <Spinner />} {needOtp ? "Verify and sign in" : "Sign in"}</button>
      {cfg?.signup_enabled
        ? <p className="small muted">New to ASF? <Link href="/signup" className="gold">Create a free trial account</Link></p>
        : <p className="xs faint">Access is by invitation from your organisation administrator.</p>}
      <p className="xs faint">Sessions are protected with HTTP-only cookies, account lockout and optional MFA.</p>
    </form>
  );
}

export default function LoginPage() {
  return <AuthLayout><Suspense><LoginForm /></Suspense></AuthLayout>;
}
