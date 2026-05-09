import React, { createContext, useContext, useEffect, useRef, useState } from "react";
import { useAuth } from "./AuthContext";
import { API } from "../lib/api";

const WSContext = createContext(null);

export function WSProvider({ children }) {
  const { user } = useAuth();
  const wsRef = useRef(null);
  const listenersRef = useRef(new Set());
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!user) {
      if (wsRef.current) {
        try { wsRef.current.close(); } catch (_) {}
        wsRef.current = null;
        setConnected(false);
      }
      return;
    }
    const token = localStorage.getItem("access_token");
    if (!token) return;

    const wsBase = (process.env.REACT_APP_BACKEND_URL || "").replace(/^http/, "ws");
    const url = `${wsBase}/api/ws?token=${encodeURIComponent(token)}`;

    let alive = true;
    let retries = 0;

    const connect = () => {
      if (!alive) return;
      const ws = new WebSocket(url);
      wsRef.current = ws;
      ws.onopen = () => {
        setConnected(true);
        retries = 0;
      };
      ws.onmessage = (e) => {
        try {
          const data = JSON.parse(e.data);
          listenersRef.current.forEach((fn) => {
            try { fn(data); } catch (_) {}
          });
        } catch (_) {}
      };
      ws.onclose = () => {
        setConnected(false);
        if (alive) {
          retries += 1;
          setTimeout(connect, Math.min(1000 * retries, 5000));
        }
      };
      ws.onerror = () => {
        try { ws.close(); } catch (_) {}
      };
    };
    connect();

    return () => {
      alive = false;
      if (wsRef.current) {
        try { wsRef.current.close(); } catch (_) {}
      }
    };
  }, [user]);

  const subscribe = (fn) => {
    listenersRef.current.add(fn);
    return () => listenersRef.current.delete(fn);
  };

  return (
    <WSContext.Provider value={{ connected, subscribe }}>
      {children}
    </WSContext.Provider>
  );
}

export const useWS = () => useContext(WSContext);
