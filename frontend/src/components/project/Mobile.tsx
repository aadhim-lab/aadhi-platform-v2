"use client";
import { Apple, Copy, Download, Mail, Send, Smartphone, Upload } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useAuth } from "@/components/AuthContext";
import { Alert, Card, Empty, ErrorBox, Field, Modal, Status } from "@/components/ui";
import { api, fmtDate, useApi } from "@/lib/api";

const PLATFORM: Record<string, string> = { android: "Android", ios: "iPhone" };
const KIND: Record<string, string> = {
  "android-apk": "Test APK", "android-aab": "Play Store bundle", "ios-simulator": "iPhone simulator app", "ios-ipa": "TestFlight IPA",
};

export default function Mobile({ project }: { project: any }) {
  const { can } = useAuth();
  const { data, reload } = useApi<any>(`/projects/${project.id}/mobile`, 15000);
  const [err, setErr] = useState<string | null>(null);
  const [ok, setOk] = useState<string | null>(null);
  const [apiUrl, setApiUrl] = useState("");
  const [share, setShare] = useState<{ build: any; art: any } | null>(null);
  if (!data || !data.has_mobile_app) return null;

  async function call(path: string, json?: unknown, msg?: string) {
    setErr(null); setOk(null);
    try { const r = await api(`/projects/${project.id}${path}`, { method: "POST", json }); if (msg) setOk(msg); reload(); return r; }
    catch (e) { setErr((e as Error).message); }
  }
  async function copyLink(b: any, a: any) {
    const r: any = await call(`/mobile/builds/${b.id}/link?artifact_id=${a.artifact_id}`);
    if (r?.url) { await navigator.clipboard.writeText(r.url).catch(() => undefined); setOk(`Download link copied. It works for 7 days: ${r.url}`); }
  }
  const build = (platform: string, purpose: string) =>
    call("/mobile/builds", { platform, purpose, api_base_url: apiUrl.trim() },
      purpose === "store" ? "Store release requested. It starts once someone with deployment rights approves it." : `${PLATFORM[platform]} build started on GitHub.`);
  const ready = data.repository_connected && data.published_branch;

  return (
    <Card title="Mobile app" icon={<Smartphone size={16} />}>
      <ErrorBox error={err} />
      {ok && <Alert kind="ok">{ok}</Alert>}
      {!data.repository_connected ? (
        <Alert kind="warn">Builds run on GitHub. Connect a repository to this project in <b>Code &amp; repository</b> first.</Alert>
      ) : !data.published_branch ? (
        <Alert kind="info">
          The app hasn&apos;t been published to GitHub yet.{" "}
          {can("projects.edit") && <button className="btn sm primary" onClick={() => call("/mobile/publish", undefined, "Publishing to GitHub. Builds can start in a minute.")}><Upload size={13} /> Publish to GitHub</button>}
        </Alert>
      ) : (
        <div className="xs muted" style={{ marginBottom: 8 }}>App ID <span className="mono">{data.app_id}</span> · builds from <span className="mono">{data.published_branch}</span></div>
      )}
      {ready && can("workflow.run") && <>
        <Field label="Backend URL the app connects to" hint="Optional. Example: https://api.yourapp.com. Used in every build until you change it.">
          <input className="in" placeholder="https://api.yourapp.com" value={apiUrl} onChange={(e) => setApiUrl(e.target.value)} />
        </Field>
        <div className="grid" style={{ gridTemplateColumns: "1fr 1fr", marginTop: 10 }}>
          <div className="col" style={{ gap: 6 }}>
            <b className="small"><Smartphone size={14} /> Android</b>
            <button className="btn primary sm" onClick={() => build("android", "test")}>Build test APK</button>
            {can("deploy.execute") && (data.store_ready.android.length
              ? <span className="xs faint">To publish on Google Play, add {data.store_ready.android.join(", ")} in <Link href={`/projects/${project.id}?tab=connections`}>Connections</Link>.</span>
              : <button className="btn sm" onClick={() => build("android", "store")}><Send size={13} /> Publish to Google Play</button>)}
          </div>
          <div className="col" style={{ gap: 6 }}>
            <b className="small"><Apple size={14} /> iPhone</b>
            <button className="btn primary sm" onClick={() => build("ios", "test")}>Build simulator app</button>
            {can("deploy.execute") && (data.store_ready.ios.length
              ? <span className="xs faint">To send to TestFlight and the App Store, add {data.store_ready.ios.join(", ")} in <Link href={`/projects/${project.id}?tab=connections`}>Connections</Link>.</span>
              : <button className="btn sm" onClick={() => build("ios", "store")}><Send size={13} /> Send to TestFlight</button>)}
          </div>
        </div>
        <div className="xs faint" style={{ marginTop: 8 }}>
          An Android test APK installs on any Android phone without a store account. iPhones only install apps through
          Apple, so real-iPhone testing uses TestFlight with your Apple developer account; the simulator app runs on a Mac with Xcode.
        </div>
      </>}
      <div className="hr" />
      {!data.builds.length ? <Empty>No builds yet.</Empty> : data.builds.map((b: any) => (
        <div key={b.id} className="list-item">
          {b.platform === "ios" ? <Apple size={16} className="gold" /> : <Smartphone size={16} className="gold" />}
          <div style={{ flex: 1, minWidth: 0 }}>
            <div className="row"><b className="small">{PLATFORM[b.platform]} · {b.purpose === "store" ? "store release" : "test build"}</b><Status s={b.status} /></div>
            <div className="xs muted">{fmtDate(b.created_at)}{b.commit_sha ? ` · commit ${b.commit_sha.slice(0, 7)}` : ""}{b.run_url && <> · <a href={b.run_url} target="_blank" rel="noreferrer">GitHub run</a></>}</div>
            {b.error && <div className="xs bad">{b.error}</div>}
            {b.artifacts?.map((a: any) => (
              <div key={a.artifact_id} className="row" style={{ marginTop: 6, flexWrap: "wrap" }}>
                <span className="chip">{KIND[a.kind] || a.kind} · {(a.size / 1048576).toFixed(1)} MB</span>
                <a className="btn sm" href={`/api/v1/projects/${project.id}/artifacts/${a.artifact_id}/download`}><Download size={13} /> Download</a>
                {can("workflow.run") && <>
                  <button className="btn sm" onClick={() => setShare({ build: b, art: a })}><Mail size={13} /> Email to testers</button>
                  <button className="btn sm" onClick={() => copyLink(b, a)}><Copy size={13} /> Copy link</button>
                </>}
              </div>))}
          </div>
        </div>))}
      {share && <ShareForm project={project} build={share.build} art={share.art} onClose={() => setShare(null)} onSent={(m) => { setShare(null); setOk(m); reload(); }} />}
    </Card>
  );
}

function ShareForm({ project, build, art, onClose, onSent }: { project: any; build: any; art: any; onClose: () => void; onSent: (m: string) => void }) {
  const [emails, setEmails] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  async function send() {
    setErr(null);
    const list = emails.split(/[\s,;]+/).filter(Boolean);
    try {
      const r: any = await api(`/projects/${project.id}/mobile/builds/${build.id}/share`, { method: "POST", json: { artifact_id: art.artifact_id, emails: list, note } });
      onSent(`Sent to ${r.sent.length} tester${r.sent.length === 1 ? "" : "s"}${r.failed.length ? `; failed for ${r.failed.join(", ")}` : ""}. The link works for 7 days.`);
    } catch (e) { setErr((e as Error).message); }
  }
  return (
    <Modal title={`Email ${KIND[art.kind] || "build"} to testers`} onClose={onClose}>
      <div className="col" style={{ gap: 10 }}>
        <ErrorBox error={err} />
        <Field label="Tester emails" hint="Up to 20, separated by commas or new lines"><textarea className="in" rows={3} value={emails} onChange={(e) => setEmails(e.target.value)} /></Field>
        <Field label="Message (optional)"><textarea className="in" rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>
        <div className="row"><span className="spacer" /><button className="btn" onClick={onClose}>Cancel</button><button className="btn primary" onClick={send}><Mail size={14} /> Send</button></div>
      </div>
    </Modal>
  );
}
