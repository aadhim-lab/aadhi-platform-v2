"use client";
import { Boxes, Cloud, GitPullRequest, ShieldCheck } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { FormEvent, Suspense, useState } from "react";
import { LogoMark } from "@/components/Logo";
import { ErrorBox, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

function LoginForm() {
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [otp, setOtp] = useState("");
  const [needOtp, setNeedOtp] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      await api("/auth/login", { method: "POST", json: { email, password, otp: otp || undefined } });
      const next = params.get("next");
      window.location.href = next && next.startsWith("/") && !next.startsWith("//") ? next : "/dashboard";
    } catch (e) {
      const m = (e as Error).message;
      if (m === "mfa_required") { setNeedOtp(true); setErr(null); } else setErr(m);
    } finally { setBusy(false); }
  }

  return (
    <form onSubmit={submit} className="col" style={{ width: "min(400px, 100%)", gap: 16 }}>
      <div className="row"><LogoMark size={40} /><div><h1>Sign in to ASF</h1><p className="muted small">Autonomous Solutions Factory</p></div></div>
      <ErrorBox error={err} />
      <label className="f">Work email<input className="in" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
      <label className="f">Password<input className="in" type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} /></label>
      {needOtp && <label className="f">Authenticator code<input className="in" inputMode="numeric" autoComplete="one-time-code" autoFocus required value={otp} onChange={(e) => setOtp(e.target.value)} /></label>}
      <button className="btn primary" disabled={busy} type="submit">{busy && <Spinner />} {needOtp ? "Verify and sign in" : "Sign in"}</button>
      <p className="xs faint">Access is by invitation from your organisation administrator. Sessions are protected with HTTP-only cookies, account lockout and optional MFA.</p>
    </form>
  );
}

export default function LoginPage() {
  return (
    <div className="auth-wrap">
      <div className="auth-hero">
        <div className="row"><LogoMark size={44} /><div><b style={{ fontSize: 22, letterSpacing: ".04em" }}>ASF</b><div className="xs muted" style={{ letterSpacing: ".14em" }}>AUTONOMOUS SOLUTIONS FACTORY</div></div></div>
        <div className="col" style={{ gap: 26, maxWidth: 560 }}>
          <h1 style={{ fontSize: 38, lineHeight: 1.15 }}>Describe. Build. Deploy. <span className="gold">Autonomously.</span></h1>
          <p className="muted" style={{ fontSize: 16 }}>Turn requirements into verified, deployable solutions with a coordinated team of specialist AI agents — with approvals, evidence and full traceability.</p>
          <div className="col" style={{ gap: 16 }}>
            {[
              [Boxes, "New products & enhancements", "Requirement analysis, planning, dynamic teams and controlled execution."],
              [ShieldCheck, "Enterprise controls", "Tenant isolation, RBAC, MFA, audit trails and release gates."],
              [GitPullRequest, "GitHub delivery", "Feature branches and pull requests with test and security evidence."],
              [Cloud, "Deploy with approval", "Health-verified releases, rollback records and handover packages."],
            ].map(([Icon, t, d]: any) => (
              <div key={t} className="feature"><div className="ic"><Icon size={18} /></div><div><b>{t}</b><div className="muted small">{d}</div></div></div>
            ))}
          </div>
        </div>
        <div className="xs faint">© {new Date().getFullYear()} IntelliAadhi · intelliaadhi.io</div>
      </div>
      <div className="auth-form"><Suspense><LoginForm /></Suspense></div>
    </div>
  );
}
