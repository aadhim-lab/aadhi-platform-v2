"use client";
import { createContext, useContext } from "react";

export type Me = {
  id: string; email: string; name: string; role: string; role_name: string; mfa_enabled: boolean;
  permissions: string[]; show_prices?: boolean; tenant: { id: string; name: string; slug: string; plan: string } | null;
};
export const AuthCtx = createContext<{ me: Me | null; can: (p: string) => boolean }>({ me: null, can: () => false });
export const useAuth = () => useContext(AuthCtx);
/** Price amounts are shown to the platform team only; customers get "Request a quote". */
export const useShowPrices = () => !!useContext(AuthCtx).me?.show_prices;
