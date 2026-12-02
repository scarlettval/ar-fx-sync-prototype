import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { api, setUnauthorizedHandler, tokenStore } from "./api.js";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [checking, setChecking] = useState(Boolean(tokenStore.get()));
  const [notice, setNotice] = useState("");

  const signOutLocal = useCallback((message = "") => {
    tokenStore.set(null);
    setUser(null);
    setNotice(message);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => signOutLocal("Your session ended. Please sign in again."));
    if (!tokenStore.get()) return;
    api("/auth/me")
      .then(setUser)
      .catch(() => signOutLocal())
      .finally(() => setChecking(false));
  }, [signOutLocal]);

  const signIn = useCallback(async (username, password) => {
    const result = await api("/auth/login", { method: "POST", body: { username, password } });
    tokenStore.set(result.access_token);
    setNotice("");
    setUser(result.user);
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      signOutLocal();
    }
  }, [signOutLocal]);

  const value = {
    user,
    checking,
    notice,
    signIn,
    signOut,
    isAccountManager: user?.role === "account_manager",
    isCfo: user?.role === "cfo",
  };
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  return useContext(AuthContext);
}
