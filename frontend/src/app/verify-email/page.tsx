"use client";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useRef, useState } from "react";
import { AuthLayout } from "@/components/AuthLayout";
import { ErrorBox, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

function Verify() {
  const token = useSearchParams().get("token") || "";
  const [err, setErr] = useState<string | null>(null);
  const once = useRef(false);
  useEffect(() => {
    if (once.current) return;
    once.current = true;
    if (!token) { setErr("This link is not valid."); return; }
    api("/auth/verify-email", { method: "POST", json: { token } })
      .then(() => { window.location.href = "/dashboard?welcome=1"; })
      .catch((e) => setErr((e as Error).message));
  }, [token]);
  return (
    <div className="col" style={{ width: "min(400px, 100%)", gap: 14 }}>
      <h1>Confirming your email</h1>
      {err ? <><ErrorBox error={err} /><p className="small muted">Go to <Link href="/login" className="gold">sign in</Link> to request a new link.</p></>
        : <p className="row muted"><Spinner /> One moment…</p>}
    </div>
  );
}

export default function VerifyEmailPage() {
  return <AuthLayout><Suspense><Verify /></Suspense></AuthLayout>;
}
