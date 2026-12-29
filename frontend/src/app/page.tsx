import {
  BadgeCheck, Boxes, Bug, Building2, CheckCircle2, ClipboardCheck, FileSearch, GitPullRequest, KeyRound, Layers,
  Clock, Lock, MessageSquareQuote, Rocket, ScrollText, ShieldCheck, Sparkles, Users, Wrench,
} from "lucide-react";
import type { Metadata } from "next";
import Link from "next/link";
import { PricingPlans, WebsiteQuoteButton } from "@/components/PricingPlans";
import { PublicPage } from "@/components/PublicChrome";

export const metadata: Metadata = {
  title: "ASF — Autonomous Solutions Factory | From requirement to reviewed code",
  description:
    "ASF turns a written business requirement into a plan, a team of specialist AI agents, reviewed code and a release package — with approvals, evidence and an audit trail at every step.",
};

const WHAT = [
  [Sparkles, "New products", "Describe an app, portal or service in plain language. ASF analyses it, plans it and builds it with a team of agents."],
  [Wrench, "Enhancements", "Point ASF at an existing GitHub repository. It studies the code, assesses impact and delivers the change as a pull request."],
  [Bug, "Defect fixes", "Describe the problem. ASF reproduces it, fixes it, and re-runs review and security checks before anything ships."],
] as const;

const STEPS = [
  ["Describe", "Write the requirement or upload a document. ASF scores completeness and lists gaps, assumptions and acceptance criteria."],
  ["Plan", "It breaks the work into milestones and tasks, and forms a team: architect, developers, QA, security, DevOps and more."],
  ["Approve", "You review the scope and plan. Nothing executes until you approve it."],
  ["Build, review, correct", "Agents write the code. Review, QA and security findings become fix tasks automatically, then checks run again."],
  ["Release", "Release gates check the evidence. You get a pull request on GitHub, a release package and a runbook."],
] as const;

const WHO = [
  [Rocket, "Founders & startups", "Go from idea to a working first version without assembling a full team first."],
  [Layers, "Product teams", "Clear the backlog of enhancements and fixes while your engineers stay in control of every merge."],
  [Building2, "Agencies & consultancies", "Run many client projects in separate, isolated workspaces with their own repositories and approvals."],
  [Users, "Enterprise IT", "Roles, approvals, audit trails and budgets suited to regulated, governed delivery."],
] as const;

const TRUST = [
  [ClipboardCheck, "Approval gates", "Scope, plan, release and production each need a person's approval."],
  [GitPullRequest, "Pull requests only", "ASF writes to its own branches and opens pull requests. It never pushes to your protected branches."],
  [FileSearch, "Evidence, not claims", "Every result shows what was checked: code review, static analysis, secret and dependency scans, screenshots."],
  [ScrollText, "Full audit trail", "Every action by a person or an agent is recorded with who, what and when."],
  [Lock, "Isolation & encryption", "Each organisation's data is separate. Keys and tokens are encrypted and never shown again."],
  [KeyRound, "Your own AI key", "Bring your own Anthropic, OpenAI or compatible model key, so usage is billed to you directly and stays under your control."],
] as const;

const FAQ = [
  ["What exactly is ASF?", "ASF (Autonomous Solutions Factory) is a platform that coordinates a team of specialist AI agents to turn a written requirement into reviewed, tested code delivered as a GitHub pull request, with a release package and documentation. People stay in charge through approval gates."],
  ["What do I need to get started?", "An email address to create your free trial account. To let agents build, add an AI model API key (Anthropic recommended) under Integrations. To deliver code, connect GitHub with a fine-grained access token limited to the repositories you choose."],
  ["Does ASF change my code without asking?", "No. ASF works on its own branches and opens pull requests. Your team reviews and merges them, and your branch protection rules still apply."],
  ["Can ASF build Android and iPhone apps?", "Yes. It builds a Flutter app together with an admin web app and a public website with store badges. Test APKs and iPhone simulator builds are made on your GitHub, and you can download them or email them to testers. With your own Google Play and Apple developer accounts, approved releases are uploaded to Google Play and TestFlight. Testing on real iPhones needs an Apple developer account."],
  ["Can the apps use my existing systems?", "Yes. Connect your own database (PostgreSQL, MySQL, SQL Server, Oracle, MongoDB), OneDrive or SharePoint Excel, Google Sheets, or a document extraction service. The platform checks each connection and keeps the passwords encrypted. The AI agents never see them."],
  ["Does ASF deploy to my servers?", "Not on its own. It prepares the release package, runbook and rollback notes, and records deployments only after approval and health verification. Automated cloud provisioning is on the roadmap."],
  ["How much does ASF cost?", "Every plan is quoted for you, based on your team, the apps you need and your timeline, so you never pay for capacity you do not use. Request a quote and we reply within one business day. You can use the free trial while you decide."],
  ["What is included in the free trial?", "Up to 3 projects and 5 team members in your organisation, with every feature enabled. You use your own AI model key, so there is no hidden usage charge from us."],
  ["Is my data safe?", "Each organisation is isolated. Passwords are hashed, credentials are encrypted at rest, sessions use secure HTTP-only cookies, and you can turn on two-factor authentication."],
] as const;

export default function Home() {
  return (
    <PublicPage>
      <section className="pub-sec hero">
        <div>
          <div className="eyebrow">Autonomous Solutions Factory</div>
          <h1>From a written requirement to <span className="gold">reviewed, ready-to-merge code</span>.</h1>
          <p className="sub">
            ASF is an AI software delivery platform. Describe what you need, and a coordinated team of specialist AI agents
            analyses it, plans it, builds it, reviews and fixes it, then delivers it to your GitHub as a pull request — with your
            approval at every important step.
          </p>
          <div className="cta">
            <Link href="/signup" className="btn primary lg">Start free trial</Link>
            <a href="#how" className="btn lg">See how it works</a>
          </div>
          <p className="xs faint" style={{ marginTop: 14 }}>Free trial · no card required · bring your own AI model key</p>
        </div>
        <div className="mock" aria-hidden>
          <div className="row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
            <b>Customer portal — v1</b><span className="badge b-gold">Executing</span>
          </div>
          <div className="bar"><i style={{ width: "68%" }} /></div>
          <div className="xs muted" style={{ margin: "6px 0 10px" }}>68% · 11 agents · 3 milestones</div>
          {[
            ["Requirements analysed", "completeness 91%"],
            ["Architecture & data model", "approved"],
            ["API and web app", "in review"],
            ["Security scan", "2 findings → fix tasks"],
            ["Release gates", "waiting for evidence"],
          ].map(([a, b]) => (
            <div className="ln" key={a}><span className="row" style={{ gap: 8 }}><CheckCircle2 size={15} className="ok" />{a}</span><span className="muted xs">{b}</span></div>
          ))}
          <div className="xs faint" style={{ marginTop: 10 }}>Illustration of the project view</div>
        </div>
      </section>

      <section id="what" className="pub-sec alt">
        <div className="eyebrow">What it is for</div>
        <h2>One platform for building, improving and fixing software</h2>
        <p className="lead">ASF handles the full delivery cycle that normally needs an analyst, an architect, developers, testers and a release manager — and keeps a person in control of every decision that matters.</p>
        <div className="grid-3">
          {WHAT.map(([Icon, t, d]) => (
            <div className="tile" key={t}><div className="ic"><Icon size={20} /></div><h3>{t}</h3><p>{d}</p></div>
          ))}
        </div>
      </section>

      <section id="how" className="pub-sec">
        <div className="eyebrow">How it works</div>
        <h2>Five steps from idea to pull request</h2>
        <p className="lead">You can follow every step live: the plan, each agent&apos;s work, review findings and the evidence behind each result.</p>
        <div className="steps">
          {STEPS.map(([t, d]) => <div className="hstep" key={t}><h4>{t}</h4><p>{d}</p></div>)}
        </div>
      </section>

      <section id="who" className="pub-sec alt">
        <div className="eyebrow">Who it is for</div>
        <h2>Built for teams that need speed without losing control</h2>
        <p className="lead">Whether you are one person with an idea or an IT department with governance rules, ASF adapts to how you deliver.</p>
        <div className="grid-4">
          {WHO.map(([Icon, t, d]) => (
            <div className="tile" key={t}><div className="ic"><Icon size={20} /></div><h3>{t}</h3><p>{d}</p></div>
          ))}
        </div>
      </section>

      <section className="pub-sec">
        <div className="eyebrow">Trust & governance</div>
        <h2>Autonomous, but never unaccountable</h2>
        <p className="lead">ASF is designed around one rule: nothing important happens without evidence and a person&apos;s approval.</p>
        <div className="grid-3">
          {TRUST.map(([Icon, t, d]) => (
            <div className="tile" key={t}><div className="ic"><Icon size={20} /></div><h3>{t}</h3><p>{d}</p></div>
          ))}
        </div>
      </section>

      <section id="pricing" className="pub-sec">
        <div style={{ textAlign: "center", maxWidth: 760, margin: "0 auto 40px" }}>
          <div className="eyebrow">Pricing</div>
          <h2>Your price, built around <span className="gold">what you ship</span></h2>
          <p className="lead" style={{ margin: "0 auto" }}>No rate cards and no surprise bills. Pick the plan that sounds like you and we&apos;ll send a quote tailored to your team, your apps and your launch date.</p>
        </div>
        <PricingPlans action={(plan) => <WebsiteQuoteButton plan={plan} />} />
        <div className="quote-strip">
          <span><Clock size={15} /> Quote within one business day</span>
          <span><ShieldCheck size={15} /> Free trial while you decide</span>
          <span><MessageSquareQuote size={15} /> Or email <a className="gold" href="mailto:admin@intelliaadhi.io">admin@intelliaadhi.io</a></span>
        </div>
      </section>

      <section className="pub-sec alt">
        <div className="grid-3" style={{ alignItems: "center" }}>
          <div style={{ gridColumn: "span 2" }}>
            <div className="eyebrow">Free trial</div>
            <h2>Start building today</h2>
            <p className="lead" style={{ marginBottom: 18 }}>Create your organisation in a minute. Invite your team, connect GitHub and your AI model key, and submit your first requirement.</p>
            {["Up to 3 projects and 5 team members", "Every feature, including approvals, audit and GitHub delivery", "Your own AI key: you pay your model provider directly"].map((x) => (
              <p className="check" key={x}><BadgeCheck size={18} />{x}</p>
            ))}
          </div>
          <div className="tile" style={{ textAlign: "center" }}>
            <ShieldCheck size={28} className="gold" />
            <h3>Ready when you are</h3>
            <p style={{ marginBottom: 16 }}>No card required.</p>
            <Link href="/signup" className="btn primary lg" style={{ width: "100%" }}>Create free account</Link>
            <Link href="/quote" className="btn lg" style={{ width: "100%", marginTop: 10 }}>Request a quote</Link>
            <p className="xs faint" style={{ marginTop: 10 }}>Already have an account? <Link href="/login" className="gold">Sign in</Link></p>
          </div>
        </div>
      </section>

      <section id="faq" className="pub-sec faq">
        <div className="eyebrow">FAQ</div>
        <h2>Common questions</h2>
        <div style={{ maxWidth: 860, marginTop: 24 }}>
          {FAQ.map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}
        </div>
        <div className="row" style={{ marginTop: 26, gap: 12 }}>
          <Boxes size={18} className="gold" /><span className="muted">Ready to see it on your own requirement?</span>
          <Link href="/signup" className="btn primary">Start free trial</Link>
          <Link href="/quote" className="btn">Request a quote</Link>
        </div>
      </section>
    </PublicPage>
  );
}
