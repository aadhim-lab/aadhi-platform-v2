"use client";
import { createContext, useContext } from "react";

export type Me = {
  id: string; email: string; name: string; role: string; role_name: string; mfa_enabled: boolean;
  permissions: string[]; tenant: { id: string; name: string; slug: string; plan: string } | null;
};
export const AuthCtx = createContext<{ me: Me | null; can: (p: string) => boolean }>({ me: null, can: () => false });
export const useAuth = () => useContext(AuthCtx);
