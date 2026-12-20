"use client";
import {
  Bell, Bot, CheckSquare, Cloud, FileCode2, FolderKanban, LayoutDashboard, LogOut, PlusCircle, Search, Settings, Shield,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import { api, ago, useApi } from "@/lib/api";
import { AuthCtx, Me } from "./AuthContext";
import { Brand } from "./Logo";
import { Loading } from "./ui";

const NAV = [
  { section: "Delivery" },
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/projects/new", label: "New Requirement", icon: PlusCircle, perm: "projects.create" },
  { href: "/projects", label: "Projects", icon: FolderKanban },
  { href: "/approvals", label: "Approval Centre", icon: CheckSquare, badge: "approvals" },
  { section: "Platform" },
  { href: "/agents", label: "Agents", icon: Bot },
  { href: "/integrations", label: "Integrations", icon: Cloud },
  { href: "/admin", label: "Administration", icon: Shield, perm: "users.manage" },
  { href: "/settings", label: "Settings", icon: Settings },
] as const;

export default function Shell({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const path = usePathname();
  const router = useRouter();
  const [q, setQ] = useState("");
  const [bellOpen, setBellOpen] = useState(false);
  const notes = useApi<{ items: any[]; unread: number }>(me ? "/notifications" : null, 20000);
  const pending = useApi<any[]>(me ? "/approvals?status=pending" : null, 20000);

  useEffect(() => {
    api<Me>("/auth/me").then(setMe).catch(() => router.replace(`/login?next=${encodeURIComponent(path)}`));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  if (!me) return <Loading text="Signing in" />;
  const can = (p: string) => me.permissions.includes(p);
  const active = (href: string) => (href === "/projects" ? path === "/projects" || (path.startsWith("/projects/") && path !== "/projects/new") : path.startsWith(href));

  async function logout() {
    await api("/auth/logout", { method: "POST" }).catch(() => null);
    window.location.href = "/login";
  }

  return (
    <AuthCtx.Provider value={{ me, can }}>
      <div className="shell">
        <aside className="sidebar">
          <Brand />
          <nav className="nav">
            {NAV.map((n, i) => {
              if ("section" in n) return <div key={i} className="nav-section">{n.section}</div>;
              if ("perm" in n && n.perm && !can(n.perm)) return null;
              const Icon = n.icon;
              const count = "badge" in n && pending.data ? pending.data.length : 0;
              return (
                <Link key={n.href} href={n.href} className={active(n.href) ? "active" : ""}>
                  <Icon size={17} /> {n.label}
                  {count > 0 && <span className="badge b-orange plain">{count}</span>}
                </Link>
              );
            })}
          </nav>
          <span className="spacer" />
          <a className="nav" href="/api/v1/docs" target="_blank" rel="noreferrer">
            <span className="row muted small" style={{ padding: "8px 10px" }}><FileCode2 size={15} /> API reference</span>
          </a>
          <div className="card" style={{ padding: 12, marginTop: 8 }}>
            <div className="xs faint">Organisation</div>
            <div style={{ fontWeight: 650 }}>{me.tenant?.name}</div>
            <div className="xs muted">{me.tenant?.plan} plan</div>
          </div>
        </aside>
        <div className="main">
          <header className="topbar">
            <form className="search" onSubmit={(e) => { e.preventDefault(); router.push(`/projects?q=${encodeURIComponent(q)}`); }}>
              <Search size={15} /><input placeholder="Search projects…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search projects" />
            </form>
            <span className="spacer" />
            <div style={{ position: "relative" }}>
              <button className="btn ghost" aria-label="Notifications" onClick={() => { setBellOpen(!bellOpen); if (!bellOpen && notes.data?.unread) api("/notifications/read", { method: "POST" }).then(notes.reload); }}>
                <Bell size={18} />
                {!!notes.data?.unread && <span className="badge b-red plain" style={{ position: "absolute", top: -2, right: -2, padding: "0 6px" }}>{notes.data.unread}</span>}
              </button>
              {bellOpen && (
                <div className="card" style={{ position: "absolute", right: 0, top: 44, width: 360, maxHeight: 440, overflow: "auto", zIndex: 30 }}>
                  <h3 style={{ marginBottom: 8 }}>Notifications</h3>
                  {!notes.data?.items.length && <div className="muted small">No notifications yet.</div>}
                  {notes.data?.items.map((n) => (
                    <Link key={n.id} href={n.link || "#"} className="list-item" onClick={() => setBellOpen(false)}>
                      <span className="dot" style={{ background: n.kind === "blocker" ? "#ef4444" : n.kind === "approval" ? "#f97316" : n.kind === "success" ? "#22c55e" : "#3b82f6" }} />
                      <div style={{ minWidth: 0 }}><div style={{ fontWeight: 600 }}>{n.title}</div><div className="small muted" style={{ overflowWrap: "anywhere" }}>{n.body}</div><div className="xs faint">{ago(n.created_at)}</div></div>
                    </Link>
                  ))}
                </div>
              )}
            </div>
            <div className="row">
              <div className="avatar" title={me.email}>{me.name.split(" ").map((x) => x[0]).join("").slice(0, 2).toUpperCase()}</div>
              <div className="small" style={{ lineHeight: 1.2 }}><div style={{ fontWeight: 600 }}>{me.name}</div><div className="faint xs">{me.role_name}</div></div>
              <button className="btn ghost sm" onClick={logout} aria-label="Sign out" title="Sign out"><LogOut size={16} /></button>
            </div>
          </header>
          <main className="content">{children}</main>
        </div>
      </div>
    </AuthCtx.Provider>
  );
}
