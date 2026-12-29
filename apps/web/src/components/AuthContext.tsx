"use client";

import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";

import {
  type UserRole,
  type UserSettingsRead,
  type UserSettingsUpdate,
  getAccessToken,
  getMeApiV1AuthMeGet,
  loginApiV1AuthLoginPost,
  logoutAllSessionsApiV1AuthLogoutAllPost,
  logoutApiV1AuthLogoutPost,
  refreshSessionViaCookie,
  registerApiV1AuthRegisterPost,
  registerSessionExpiredHandler,
  setAccessToken,
  updateUserSettingsApiV1AuthSettingsPatch,
} from "@/lib/api";
import { USER_ROLE } from "@/lib/constants";

interface AuthContextValue {
  user: UserSettingsRead | null;
  checking: boolean;
  isAuthenticated: boolean;
  isAdmin: boolean;
  hasRole: (role: UserRole) => boolean;
  login: (email: string, password: string) => Promise<boolean>;
  register: (email: string, password: string) => Promise<boolean>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  updateSettings: (payload: UserSettingsUpdate) => Promise<UserSettingsRead | null>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<UserSettingsRead | null>(null);
  const [checking, setChecking] = useState<boolean>(true);

  const refreshUser = useCallback(async () => {
    setChecking(true);
    try {
      if (!getAccessToken()) {
        const refreshed = await refreshSessionViaCookie();
        if (!refreshed) {
          setUser(null);
          return;
        }
      }
      const response = await getMeApiV1AuthMeGet();
      setUser(response.data ?? null);
    } catch {
      setUser(null);
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    registerSessionExpiredHandler(() => {
      setUser(null);
    });
    void refreshUser();
  }, [refreshUser]);

  const login = useCallback(
    async (email: string, password: string): Promise<boolean> => {
      const response = await loginApiV1AuthLoginPost({ body: { email, password } });
      if (response.data) {
        setAccessToken(response.data.access_token);
        await refreshUser();
        return true;
      }
      return false;
    },
    [refreshUser]
  );

  const register = useCallback(
    async (email: string, password: string): Promise<boolean> => {
      const response = await registerApiV1AuthRegisterPost({ body: { email, password } });
      if (response.data) {
        setAccessToken(response.data.access_token);
        await refreshUser();
        return true;
      }
      return false;
    },
    [refreshUser]
  );

  const logout = useCallback(async (): Promise<void> => {
    try {
      await logoutApiV1AuthLogoutPost({});
    } catch {
      // Best-effort cookie revocation
    }
    setAccessToken(null);
    setUser(null);
  }, []);

  const logoutAll = useCallback(async (): Promise<void> => {
    try {
      await logoutAllSessionsApiV1AuthLogoutAllPost();
    } catch {
      // Best-effort revocation
    }
    setAccessToken(null);
    setUser(null);
  }, []);

  const updateSettings = useCallback(
    async (payload: UserSettingsUpdate): Promise<UserSettingsRead | null> => {
      const response = await updateUserSettingsApiV1AuthSettingsPatch({ body: payload });
      if (response.data) {
        setUser(response.data);
        return response.data;
      }
      return null;
    },
    []
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      checking,
      isAuthenticated: user !== null,
      isAdmin: user?.role === USER_ROLE.ADMIN,
      hasRole: (role: UserRole) => user?.role === role,
      login,
      register,
      logout,
      logoutAll,
      updateSettings,
      refreshUser,
    }),
    [user, checking, login, register, logout, logoutAll, updateSettings, refreshUser]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
