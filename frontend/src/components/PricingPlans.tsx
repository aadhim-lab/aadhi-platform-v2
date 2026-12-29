import { Building2, Check, Rocket, Sparkles, Zap } from "lucide-react";
import Link from "next/link";
import { ReactNode } from "react";

/** Plans without price amounts: every plan is quoted for the customer. Shared by the website and the app. */
export const PLANS = [
  {
    key: "launch", name: "Launch", icon: Rocket, tagline: "Ship your first app fast",
    blurb: "For founders and small teams turning one idea into a working product.",
    features: ["Web, Android and iPhone apps from a written idea", "Live preview link before anything goes to GitHub",
      "Review, QA and security checks on every change", "Your own GitHub, delivered as pull requests"],
  },
  {
    key: "scale", name: "Scale", icon: Zap, tagline: "Your AI delivery team, on tap", featured: true,
    blurb: "For product teams and agencies running many projects at once.",
    features: ["Everything in Launch", "Many projects in parallel with roles for your team",
      "Approval gates for scope, plan, release and production", "Test builds emailed straight to your testers"],
  },
  {
    key: "enterprise", name: "Enterprise", icon: Building2, tagline: "Governed delivery at scale",
    blurb: "For IT departments with governance, audit and data rules.",
    features: ["Everything in Scale", "Full audit trail of every person and agent action",
      "Private AI models on your own servers, or your own model keys", "Onboarding and support terms set in your quote"],
  },
] as const;

export function PricingPlans({ action }: { action: (plan: string) => ReactNode }) {
  return (
    <div className="plans">
      {PLANS.map((p) => (
        <div key={p.key} className={`plan ${"featured" in p && p.featured ? "featured" : ""}`}>
          {"featured" in p && p.featured && <span className="plan-flag"><Sparkles size={13} /> Most popular</span>}
          <div className="plan-ic"><p.icon size={20} /></div>
          <h3>{p.name}</h3>
          <div className="plan-tag">{p.tagline}</div>
          <div className="plan-price"><span>Custom quote</span><small>tailored to your team</small></div>
          <p className="plan-blurb">{p.blurb}</p>
          <ul>{p.features.map((f) => <li key={f}><Check size={15} />{f}</li>)}</ul>
          <div className="plan-cta">{action(p.key)}</div>
        </div>
      ))}
    </div>
  );
}

export function WebsiteQuoteButton({ plan }: { plan: string }) {
  return <Link href={`/quote?plan=${plan}`} className="btn primary lg" style={{ width: "100%" }}>Request a quote</Link>;
}
