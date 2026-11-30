import { createContext, useCallback, useContext, useState, useEffect, useRef } from 'react';
import { useLocation } from 'react-router-dom';
import { getBillingStatus, getMe } from '../api/client';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const location = useLocation();
  const [user, setUser]       = useState(null);
  const [loading, setLoading] = useState(true);
  const [planState, setPlanState] = useState(() => ({
    status: null, loading: Boolean(localStorage.getItem('aipod_token')), error: false,
  }));
  const planRequest = useRef(0);

  const refreshPlan = useCallback(async () => {
    const token = localStorage.getItem('aipod_token');
    if (!token) return null;
    const requestId = ++planRequest.current;
    setPlanState(prev => ({ ...prev, loading: true }));
    try {
      const status = await getBillingStatus();
      if (requestId === planRequest.current && token === localStorage.getItem('aipod_token')) {
        setPlanState({ status, loading: false, error: false });
      }
      return status;
    } catch (error) {
      if (requestId === planRequest.current) {
        setPlanState(prev => ({ ...prev, loading: false, error: true }));
      }
      throw error;
    }
  }, []);

  useEffect(() => {
    const token = localStorage.getItem('aipod_token');
    if (token) {
      getMe()
        .then(setUser)
        .catch((err) => {
          if (err?.status === 401) {
            // Only clear the session JWT if unauthorized, preserving aipod_pk / aipod_sk
            localStorage.removeItem('aipod_token');
          }
          setUser(null);
        })
        .finally(() => setLoading(false));
    } else {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!user) return;
    refreshPlan().catch(() => {});
  }, [user?.tenant_id, location.pathname, refreshPlan]);

  useEffect(() => {
    if (!user) return;
    const onVisible = () => {
      if (document.visibilityState === 'visible') refreshPlan().catch(() => {});
    };
    document.addEventListener('visibilitychange', onVisible);
    const timer = window.setInterval(onVisible, 60_000);
    return () => {
      document.removeEventListener('visibilitychange', onVisible);
      window.clearInterval(timer);
    };
  }, [user?.tenant_id, refreshPlan]);

  const login = (token, userData) => {
    localStorage.setItem('aipod_token', token);
    if (userData.public_key) localStorage.setItem('aipod_pk', userData.public_key);
    setPlanState({ status: null, loading: true, error: false });
    setUser(userData);
  };

  const logout = () => {
    planRequest.current += 1;
    setPlanState({ status: null, loading: false, error: false });
    localStorage.removeItem('aipod_token');
    localStorage.removeItem('aipod_pk');
    localStorage.removeItem('aipod_sk');
    setUser(null);
  };

  return (
    <AuthContext.Provider value={{ user, setUser, login, logout, loading, planState, refreshPlan }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);
