"use client";
import { MessageSquareQuote } from "lucide-react";
import { useState } from "react";
import { Alert, Field, Modal } from "@/components/ui";
import { api } from "@/lib/api";

/** "Request a quote" button: customers ask the platform team for a price instead of seeing price amounts. */
export function RequestQuote({ projectId, topic = "project", label = "Request a quote", small, block }:
  { projectId?: string; topic?: string; label?: string; small?: boolean; block?: boolean }) {
  const [open, setOpen] = useState(false);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  async function send() {
    setBusy(true); setErr(null);
    try {
      await api("/quotes", { method: "POST", json: { project_id: projectId || null, topic, message: msg } });
      setDone("Thanks. Your quote request has been sent, and we will reply by email and in Administration › Quotes.");
    } catch (x) { setErr((x as Error).message); } finally { setBusy(false); }
  }

  return (<>
    <button className={`btn ${small ? "sm" : block ? "lg" : ""} primary`} style={block ? { width: "100%" } : undefined} onClick={() => { setOpen(true); setDone(null); setErr(null); }}>
      <MessageSquareQuote size={15} />{label}
    </button>
    {open && <Modal title="Request a quote" onClose={() => setOpen(false)}>
      {done ? <Alert kind="ok">{done}</Alert> : <>
        <p className="small muted" style={{ marginTop: 0 }}>Tell us what you need and any deadline. Our team will prepare a quote for you.</p>
        <Field label="Details (optional)">
          <textarea className="in" rows={5} maxLength={4000} value={msg} onChange={(e) => setMsg(e.target.value)}
            placeholder="For example: number of users, launch date, hosting or support needs" />
        </Field>
        {err && <Alert kind="err">{err}</Alert>}
        <div className="row" style={{ justifyContent: "flex-end", gap: 8, marginTop: 12 }}>
          <button className="btn" onClick={() => setOpen(false)}>Cancel</button>
          <button className="btn primary" disabled={busy} onClick={send}>{busy ? "Sending…" : "Send request"}</button>
        </div>
      </>}
    </Modal>}
  </>);
}
