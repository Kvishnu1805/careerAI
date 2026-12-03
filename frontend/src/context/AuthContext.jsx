import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import api from '../api/client';

const AuthContext = createContext(null);

const toStoredUser = (userData) => ({
  id: userData.id,
  email: userData.email,
});

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(() => {
    try {
      const saved = localStorage.getItem('careerai_user');
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });
  const [token, setToken] = useState(() => localStorage.getItem('careerai_token') || null);
  const [loading, setLoading] = useState(() => {
    const savedToken = localStorage.getItem('careerai_token');
    const savedUser = localStorage.getItem('careerai_user');
    return Boolean(savedToken && !savedUser);
  });

  const logout = useCallback(() => {
    localStorage.removeItem('careerai_token');
    localStorage.removeItem('careerai_user');
    setToken(null);
    setUser(null);
  }, []);

  // Silently sync user profile on mount when a session token is present
  useEffect(() => {
    const storedToken = localStorage.getItem('careerai_token');
    if (!storedToken) return;

    let cancelled = false;
    api
      .get('/profile')
      .then((res) => {
        if (!cancelled) {
          setUser(res.data);
          const minimal = JSON.stringify(toStoredUser(res.data));
          if (localStorage.getItem('careerai_user') !== minimal) {
            localStorage.setItem('careerai_user', minimal);
          }
        }
      })
      .catch((err) => {
        console.warn('Session expired or could not fetch profile:', err);
        if (!cancelled) logout();
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [logout]);

  const login = async (email, password) => {
    const res = await api.post('/auth/login', { email, password });
    const { access_token, user: userData } = res.data;
    // Store only essential session data (id, email, JWT token) in localStorage on login
    localStorage.setItem('careerai_token', access_token);
    localStorage.setItem('careerai_user', JSON.stringify(toStoredUser(userData)));
    setToken(access_token);
    setUser(userData);
    return userData;
  };

  const register = async (name, email, password, target_role, skills = []) => {
    // Sign up creates the account without logging in or storing tokens in localStorage
    const res = await api.post('/auth/register', {
      name,
      email,
      password,
      target_role,
      skills,
    });
    return res.data.user;
  };

  const updateProfileState = (updatedUser) => {
    setUser(updatedUser);
    if (localStorage.getItem('careerai_token')) {
      localStorage.setItem('careerai_user', JSON.stringify(toStoredUser(updatedUser)));
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        loading,
        isAuthenticated: !!token,
        login,
        register,
        logout,
        updateProfileState,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
