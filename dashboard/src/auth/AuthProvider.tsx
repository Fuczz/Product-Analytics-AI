import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { api, type Me } from '../api/client';
type Auth = { me: Me | null; loading: boolean; login: (u: string, p: string, remember: boolean) => Promise<void>; logout: () => void; signOut: () => Promise<void>; can: (permission: string) => boolean };
const Context = createContext<Auth | null>(null);
export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);
  const logout = () => { sessionStorage.removeItem('token'); localStorage.removeItem('token'); setMe(null); };
  const signOut = async () => { try { await api.logout(); } catch { /* clear local session even if the API is unavailable */ } logout(); };
  useEffect(() => {
    const expire = () => logout(); window.addEventListener('auth:expired', expire);
    // Resolve either a saved bearer token or the shared HttpOnly staff cookie.
    api.me().then(setMe).catch(() => {
      if (sessionStorage.getItem('token') || localStorage.getItem('token')) logout();
    }).finally(() => setLoading(false));
    return () => window.removeEventListener('auth:expired', expire);
  }, []);
  const login = async (username: string, password: string, remember: boolean) => {
    const data = await api.login(username, password);
    if (remember) localStorage.setItem('token', data.token); else sessionStorage.setItem('token', data.token);
    try { setMe(await api.me()); } catch (error) { logout(); throw error; }
  };
  const value = useMemo(() => ({ me, loading, login, logout, signOut, can: (p: string) => !!me?.permissions.includes(p) }), [me, loading]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}
export function useAuth() { const value = useContext(Context); if (!value) throw new Error('useAuth must be inside AuthProvider'); return value; }
