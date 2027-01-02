"use client";
import { AlertTriangle, CheckCircle2, Info, Loader2, X } from "lucide-react";
import { ReactNode, useEffect } from "react";
import { label } from "@/lib/api";

const STATUS_COLOR: Record<string, string> = {
  done: "b-green", completed: "b-green", delivered: "b-green", approved: "b-green", passed: "b-green", live: "b-green",
  resolved: "b-green", verified: "b-green", active: "b-green", covered: "b-blue", captured: "b-green", merged: "b-purple",
  running: "b-gold", deploying: "b-gold", verifying: "b-gold", fixing: "b-gold", queued: "b-blue", ready: "b-blue",
  pending: "b-blue", planned: "b-blue", analysed: "b-blue", open: "b-orange", awaiting_approval: "b-orange",
  paused: "b-orange", draft: "", prepared: "b-blue", unverified: "b-orange",
  blocked: "b-red", failed: "b-red", rejected: "b-red", release_blocked: "b-red", cancelled: "", critical: "b-red",
  building: "b-gold", succeeded: "b-green", published: "b-purple", reachable: "b-blue", untested: "",
  high: "b-red", medium: "b-orange", low: "b-blue", rolled_back: "b-orange", superseded: "", revoked: "b-red",
};

export function Status({ s, text }: { s?: string | null; text?: string }) {
  if (!s) return null;
  return <span className={`badge ${STATUS_COLOR[s] ?? ""}`}>{text ?? label(s)}</span>;
}

export function Spinner({ size = 16 }: { size?: number }) {
  return <Loader2 size={size} className="spin" aria-label="Loading" />;
}

export function Loading({ text = "Loading" }: { text?: string }) {
  return <div className="row muted" style={{ padding: 24 }}><Spinner /> {text}…</div>;
}

export function ErrorBox({ error }: { error?: string | null }) {
  if (!error) return null;
  return <div className="alert err"><AlertTriangle size={16} /> <div>{error}</div></div>;
}

export function Alert({ kind = "info", children }: { kind?: "info" | "warn" | "ok" | "err"; children: ReactNode }) {
  const Icon = kind === "ok" ? CheckCircle2 : kind === "info" ? Info : AlertTriangle;
  return <div className={`alert ${kind}`}><Icon size={16} style={{ flex: "none", marginTop: 1 }} /><div>{children}</div></div>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

export function Progress({ value, gold }: { value: number; gold?: boolean }) {
  return <div className={`progress ${gold ? "gold" : ""}`}><i style={{ width: `${Math.max(0, Math.min(100, value))}%` }} /></div>;
}

export function Ring({ value, size = 92, stroke = 9, color = "#22c55e" }: { value: number; size?: number; stroke?: number; color?: string }) {
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  return (
    <svg width={size} height={size} role="img" aria-label={`${Math.round(value)}% complete`}>
      <circle cx={size / 2} cy={size / 2} r={r} stroke="#1d2b4a" strokeWidth={stroke} fill="none" />
      <circle cx={size / 2} cy={size / 2} r={r} stroke={color} strokeWidth={stroke} fill="none" strokeLinecap="round"
        strokeDasharray={c} strokeDashoffset={c * (1 - value / 100)} transform={`rotate(-90 ${size / 2} ${size / 2})`} />
      <text x="50%" y="50%" dominantBaseline="central" textAnchor="middle" fill="#e6edf8" fontSize={size / 4.6} fontWeight={700}>
        {Math.round(value)}%
      </text>
    </svg>
  );
}

export function Modal({ title, onClose, children, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
  return (
    <div className="modal-bg" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-modal style={wide ? { width: "min(1100px,100%)" } : undefined}>
        <div className="row" style={{ marginBottom: 14 }}>
          <h2>{title}</h2><span className="spacer" />
          <button className="btn ghost sm" onClick={onClose} aria-label="Close"><X size={16} /></button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function Field({ label: l, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return <label className="f">{l}{hint && <span className="hint">{hint}</span>}{children}</label>;
}

export function Card({ title, icon, actions, children, style }: { title?: ReactNode; icon?: ReactNode; actions?: ReactNode; children: ReactNode; style?: React.CSSProperties }) {
  return (
    <section className="card" style={style}>
      {(title || actions) && <div className="card-h"><h3>{icon}{title}</h3><span className="spacer" />{actions}</div>}
      {children}
    </section>
  );
}

export function Bars({ data, height = 120, color = "#3b82f6" }: { data: { label: string; value: number }[]; height?: number; color?: string }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  const w = 100 / Math.max(1, data.length);
  return (
    <svg viewBox={`0 0 100 ${height / 2 + 14}`} width="100%" height={height + 28} preserveAspectRatio="none" role="img" aria-label="Bar chart">
      {data.map((d, i) => {
        const h = (d.value / max) * (height / 2 - 4);
        return (
          <g key={i}>
            <rect x={i * w + w * 0.2} y={height / 2 - h} width={w * 0.6} height={Math.max(h, 0.6)} rx={1} fill={color} opacity={d.value ? 0.95 : 0.25}>
              <title>{`${d.label}: ${d.value}`}</title>
            </rect>
            <text x={i * w + w / 2} y={height / 2 + 9} fontSize={3.6} textAnchor="middle" fill="#8ea0bf">{d.label}</text>
          </g>
        );
      })}
    </svg>
  );
}
