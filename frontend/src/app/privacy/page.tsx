import type { Metadata } from "next";
import { PublicPage } from "@/components/PublicChrome";

export const metadata: Metadata = { title: "Privacy notice — ASF" };

export default function Privacy() {
  return (
    <PublicPage>
      <article className="legal">
        <h1>Privacy notice</h1>
        <p>Last updated: 20 December 2026</p>
        <p>This notice explains what the Autonomous Solutions Factory (&ldquo;ASF&rdquo;) at intelliaadhi.io, operated by IntelliAadhi, collects and why.</p>
        <h2>What we collect</h2>
        <ul>
          <li><b>Account data:</b> your name, email address, organisation name and a hashed password (never the password itself).</li>
          <li><b>Content you provide:</b> requirements, uploaded documents, and the code and artifacts generated for your projects.</li>
          <li><b>Credentials you connect:</b> AI model keys, GitHub tokens and cloud connection details, stored encrypted and never shown again after saving.</li>
          <li><b>Security and audit records:</b> sign-in events, IP addresses and actions taken in your organisation, kept so you can see who did what.</li>
        </ul>
        <h2>How we use it</h2>
        <ul>
          <li>To run the service: analyse your requirements, run agents, and deliver results to the services you connect.</li>
          <li>To keep accounts secure: verification emails, lockout after failed sign-ins, abuse prevention.</li>
          <li>We do not sell your data and do not use your content to train AI models.</li>
        </ul>
        <h2>Who it is shared with</h2>
        <p>Your project content is sent to the AI model provider and the repositories <em>you</em> configure, only to perform the work you request. Our hosting provider stores the data on our behalf. We disclose data to authorities only when legally required.</p>
        <h2>Isolation and security</h2>
        <p>Each organisation&apos;s data is logically isolated. Traffic is encrypted with TLS, credentials are encrypted at rest, and access inside your organisation is controlled by roles you assign.</p>
        <h2>Retention and your choices</h2>
        <p>We keep your data while your organisation is active. Database backups are kept for up to 14 days. You can ask an administrator to export or delete your organisation&apos;s data, and you can correct your account details at any time.</p>
      </article>
    </PublicPage>
  );
}
