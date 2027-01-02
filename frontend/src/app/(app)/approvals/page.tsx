"use client";
import ApprovalsList from "@/components/project/Approvals";
export default function ApprovalsPage() {
  return (<>
    <div className="page-h"><div><h1>Approval Centre</h1><p>Scope, budget, deployment and change-request decisions across all projects. Every decision is audited.</p></div></div>
    <ApprovalsList />
  </>);
}
