import { Clock, MessageSquareQuote, ShieldCheck, Sparkles } from "lucide-react";
import type { Metadata } from "next";
import { Suspense } from "react";
import { PublicPage } from "@/components/PublicChrome";
import QuoteForm from "./QuoteForm";

export const metadata: Metadata = {
  title: "Request a quote | ASF — Autonomous Solutions Factory",
  description: "Tell us what you want to build. We will send a quote tailored to your team, projects and timeline.",
};

export default function QuotePage() {
  return (
    <PublicPage>
      <section className="pub-sec">
        <div className="quote-wrap">
          <div>
            <div className="eyebrow">Request a quote</div>
            <h1 style={{ fontSize: 42, lineHeight: 1.1, margin: "0 0 16px" }}>Tell us what you want to build.<br /><span className="gold">We&apos;ll price it for you.</span></h1>
            <p className="lead" style={{ color: "var(--muted)", fontSize: 17, lineHeight: 1.6 }}>
              No price lists and no surprises. Every ASF plan is quoted for your team, the apps you need and when you need them.</p>
            {[[Clock, "A reply within one business day"], [Sparkles, "A quote that fits your projects, not a one-size price"],
              [ShieldCheck, "Free trial while you decide: no card required"], [MessageSquareQuote, "Questions first? Email admin@intelliaadhi.io"]].map(([Icon, t]) => {
              const I = Icon as typeof Clock;
              return <p className="check" key={t as string}><I size={18} />{t as string}</p>;
            })}
          </div>
          <Suspense><QuoteForm /></Suspense>
        </div>
      </section>
    </PublicPage>
  );
}
