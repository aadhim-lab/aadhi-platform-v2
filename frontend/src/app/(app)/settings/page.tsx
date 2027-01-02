"use client";
import { KeyRound, ShieldCheck } from "lucide-react";
import { FormEvent, useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, ErrorBox, Field } from "@/components/ui";
import { api } from "@/lib/api";

export default function SettingsPage() {
  const { me } = useAuth();
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [mfa, setMfa] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [enabled, setEnabled] = useState(me?.mfa_enabled);
  async function run(fn: () => Promise<void>) { setErr(null); setMsg(null); try { await fn(); } catch (x) { setErr((x as Error).message); } }
  return (<>
    <div className="page-h"><div><h1>Settings</h1><p>{me?.name} · {me?.email} · {me?.role_name}</p></div></div>
    <ErrorBox error={err} />{msg && <Alert kind="ok">{msg}</Alert>}
    <div className="grid g2" style={{ marginTop: 12, alignItems: "start" }}>
      <Card title="Change password" icon={<KeyRound size={16} />}>
        <form className="col" onSubmit={(e: FormEvent) => { e.preventDefault(); run(async () => { await api("/auth/password", { method: "POST", json: pw }); setPw({ current_password: "", new_password: "" }); setMsg("Password changed. Other sessions were signed out."); }); }}>
          <Field label="Current password"><input className="in" type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
          <Field label="New password" hint="At least 12 characters with upper and lower case letters and a number."><input className="in" type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
          <div><button className="btn primary">Update password</button></div>
        </form>
      </Card>
      <Card title="Multi-factor authentication" icon={<ShieldCheck size={16} />}>
        {enabled ? <>
          <Alert kind="ok">MFA is enabled for your account.</Alert>
          <form className="row" style={{ marginTop: 12 }} onSubmit={(e) => { e.preventDefault(); run(async () => { await api("/auth/mfa/disable", { method: "POST", json: { code } }); setEnabled(false); setCode(""); setMsg("MFA disabled."); }); }}>
            <input className="in" placeholder="Current 6-digit code" value={code} onChange={(e) => setCode(e.target.value)} /><button className="btn danger">Disable MFA</button></form>
        </> : !mfa ? <>
          <p className="small muted" style={{ marginBottom: 12 }}>Protect your account with an authenticator app (Google Authenticator, Microsoft Authenticator, 1Password…).</p>
          <button className="btn primary" onClick={() => run(async () => setMfa(await api("/auth/mfa/setup", { method: "POST" })))}>Set up MFA</button>
        </> : <div className="col">
          <p className="small">Add this key to your authenticator app, then enter the 6-digit code.</p>
          <code className="chip mono" style={{ fontSize: 14, letterSpacing: ".1em", wordBreak: "break-all" }}>{mfa.secret}</code>
          <a className="xs gold" href={mfa.otpauth_uri}>Open in authenticator app</a>
          <form className="row" onSubmit={(e) => { e.preventDefault(); run(async () => { await api("/auth/mfa/enable", { method: "POST", json: { code } }); setEnabled(true); setMfa(null); setCode(""); setMsg("MFA enabled."); }); }}>
            <input className="in" inputMode="numeric" placeholder="123456" value={code} onChange={(e) => setCode(e.target.value)} /><button className="btn primary">Verify & enable</button></form>
        </div>}
      </Card>
    </div>
  </>);
}
