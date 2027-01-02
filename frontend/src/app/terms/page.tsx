import type { Metadata } from "next";
import { PublicPage } from "@/components/PublicChrome";

export const metadata: Metadata = { title: "Terms of use — ASF" };

export default function Terms() {
  return (
    <PublicPage>
      <article className="legal">
        <h1>Terms of use</h1>
        <p>Last updated: 20 December 2026</p>
        <p>These terms apply to your use of the Autonomous Solutions Factory (&ldquo;ASF&rdquo;, &ldquo;the service&rdquo;) at intelliaadhi.io, operated by IntelliAadhi (&ldquo;we&rdquo;). By creating an account you agree to them on behalf of yourself and the organisation you register.</p>
        <h2>1. The service</h2>
        <p>ASF coordinates AI agents that analyse requirements, plan work, generate code and documentation, and deliver it to repositories you connect. Output is produced by AI models and may contain errors. You are responsible for reviewing, testing and approving anything before you merge, deploy or rely on it.</p>
        <h2>2. Accounts</h2>
        <ul>
          <li>You must provide accurate information and keep your password and any connected credentials secure.</li>
          <li>The person who creates an organisation is its owner and controls who else has access.</li>
          <li>You are responsible for activity under your organisation&apos;s accounts.</li>
        </ul>
        <h2>3. Free trial</h2>
        <p>Trial organisations have usage limits shown in the product. We may change trial limits or end the trial programme with reasonable notice.</p>
        <h2>4. Your content and connected services</h2>
        <p>You keep all rights to the requirements, files and code you provide and to the output generated for you. You grant us only the rights needed to operate the service for you. When you connect a third-party service (such as an AI model provider or GitHub), your use of it is also governed by that provider&apos;s terms, and any charges it makes are between you and that provider.</p>
        <h2>5. Acceptable use</h2>
        <ul>
          <li>Do not use ASF to build malware, attack systems, infringe others&apos; rights, or break any law.</li>
          <li>Do not attempt to access other organisations&apos; data, probe or overload the service, or bypass its limits.</li>
          <li>Only connect repositories and accounts you are authorised to use.</li>
        </ul>
        <p>We may suspend accounts that break these rules.</p>
        <h2>6. Availability and changes</h2>
        <p>We work to keep ASF available and secure but do not guarantee uninterrupted service. We may update features and these terms; material changes will be announced in the product.</p>
        <h2>7. Liability</h2>
        <p>The service is provided &ldquo;as is&rdquo;. To the extent permitted by law, we are not liable for indirect or consequential losses, or for losses arising from AI-generated output you choose to use.</p>
        <h2>8. Ending your use</h2>
        <p>You can stop using ASF at any time and ask an administrator to delete your organisation and its data.</p>
      </article>
    </PublicPage>
  );
}
