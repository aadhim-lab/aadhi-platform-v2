import Link from "next/link";
import { ReactNode } from "react";
import { LogoMark } from "@/components/Logo";

export function PublicNav() {
  return (
    <nav className="pub-nav">
      <Link href="/" className="row" style={{ color: "inherit", gap: 10 }}>
        <LogoMark size={34} />
        <div><b style={{ letterSpacing: ".04em" }}>ASF</b><div className="xs muted" style={{ letterSpacing: ".12em", fontSize: 9.5 }}>AUTONOMOUS SOLUTIONS FACTORY</div></div>
      </Link>
      <div className="links">
        <a className="l" href="/#what">What it is</a>
        <a className="l" href="/#how">How it works</a>
        <a className="l" href="/#who">Who it&apos;s for</a>
        <a className="l" href="/#pricing">Pricing</a>
        <a className="l" href="/#faq">FAQ</a>
        <Link className="btn ghost" href="/login">Sign in</Link>
        <Link className="btn primary" href="/signup">Start free trial</Link>
      </div>
    </nav>
  );
}

export function PublicFooter() {
  return (
    <footer className="pub-foot">
      <div>© {new Date().getFullYear()} IntelliAadhi · Autonomous Solutions Factory</div>
      <div className="row" style={{ gap: 18 }}>
        <Link href="/quote">Request a quote</Link>
        <a href="mailto:admin@intelliaadhi.io">admin@intelliaadhi.io</a>
        <Link href="/terms">Terms of use</Link>
        <Link href="/privacy">Privacy</Link>
        <Link href="/login">Sign in</Link>
      </div>
    </footer>
  );
}

export function PublicPage({ children }: { children: ReactNode }) {
  return <div className="pub"><PublicNav />{children}<PublicFooter /></div>;
}
