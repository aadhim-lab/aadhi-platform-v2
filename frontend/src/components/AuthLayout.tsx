import { Boxes, Cloud, GitPullRequest, ShieldCheck } from "lucide-react";
import Link from "next/link";
import { ReactNode } from "react";
import { LogoMark } from "@/components/Logo";

const FEATURES: [typeof Boxes, string, string][] = [
  [Boxes, "New products & enhancements", "Requirement analysis, planning, dynamic teams and controlled execution."],
  [ShieldCheck, "Enterprise controls", "Tenant isolation, RBAC, MFA, audit trails and release gates."],
  [GitPullRequest, "GitHub delivery", "Feature branches and pull requests with test and security evidence."],
  [Cloud, "Deploy with approval", "Health-verified releases, rollback records and handover packages."],
];

export function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <div className="auth-wrap">
      <div className="auth-hero">
        <Link href="/" className="row" style={{ color: "inherit" }}><LogoMark size={44} /><div><b style={{ fontSize: 22, letterSpacing: ".04em" }}>ASF</b><div className="xs muted" style={{ letterSpacing: ".14em" }}>AUTONOMOUS SOLUTIONS FACTORY</div></div></Link>
        <div className="col" style={{ gap: 26, maxWidth: 560 }}>
          <h1 style={{ fontSize: 38, lineHeight: 1.15 }}>Describe. Build. Deploy. <span className="gold">Autonomously.</span></h1>
          <p className="muted" style={{ fontSize: 16 }}>Turn requirements into verified, deployable solutions with a coordinated team of specialist AI agents — with approvals, evidence and full traceability.</p>
          <div className="col" style={{ gap: 16 }}>
            {FEATURES.map(([Icon, t, d]) => (
              <div key={t} className="feature"><div className="ic"><Icon size={18} /></div><div><b>{t}</b><div className="muted small">{d}</div></div></div>
            ))}
          </div>
        </div>
        <div className="xs faint">© {new Date().getFullYear()} IntelliAadhi · <Link href="/terms" className="faint">Terms</Link> · <Link href="/privacy" className="faint">Privacy</Link></div>
      </div>
      <div className="auth-form">{children}</div>
    </div>
  );
}
