import React, { useEffect, useState, useCallback } from "react";
import { ThemeProvider } from "./contexts/ThemeContext";
import { LangProvider, useLang } from "./contexts/LangContext";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { WSProvider, useWS } from "./contexts/WSContext";
import { ConfirmProvider } from "./contexts/ConfirmContext";
import LoginPage from "./pages/LoginPage";
import Sidebar from "./components/Sidebar";
import SchedulePage from "./pages/SchedulePage";
import ArchivePage from "./pages/ArchivePage";
import InventoryPage from "./pages/InventoryPage";
import ChatPage from "./pages/ChatPage";
import NotificationsPage from "./pages/NotificationsPage";
import RolesPage from "./pages/RolesPage";
import MembersPage from "./pages/MembersPage";
import api from "./lib/api";
import "./index.css";

function ChannelRouter({ channel, onMenu }) {
  if (!channel) return null;
  switch (channel.type) {
    case "schedule": return <SchedulePage key={channel.id} onMenu={onMenu}/>;
    case "archive": return <ArchivePage key={channel.id} onMenu={onMenu}/>;
    case "inventory": return <InventoryPage key={channel.id} channel={channel} onMenu={onMenu}/>;
    case "chat": return <ChatPage key={channel.id} onMenu={onMenu}/>;
    case "notifications": return <NotificationsPage key={channel.id} onMenu={onMenu}/>;
    case "members": return <MembersPage key={channel.id} onMenu={onMenu}/>;
    case "roles": return <RolesPage key={channel.id} onMenu={onMenu}/>;
    default: return null;
  }
}

function Workspace() {
  const { user, can } = useAuth();
  const { subscribe } = useWS();
  const [channels, setChannels] = useState([]);
  const [activeId, setActiveId] = useState(() => localStorage.getItem("active_channel_id") || null);
  const [unreadByType, setUnreadByType] = useState({});
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);

  const loadChannels = useCallback(async () => {
    try {
      const { data } = await api.get("/channels");
      setChannels(data);
    } catch (_) {}
  }, []);

  useEffect(() => { loadChannels(); }, [loadChannels]);

  const refreshUnread = useCallback(async () => {
    if (!can("VIEW_NOTIFICATIONS")) return;
    try {
      const { data } = await api.get("/notifications/unread-count");
      setUnreadByType((p) => ({ ...p, notifications: data.count || 0 }));
    } catch (_) {}
  }, [can]);

  useEffect(() => { refreshUnread(); }, [refreshUnread]);

  useEffect(() => {
    return subscribe((evt) => {
      if (evt.type === "notification") refreshUnread();
    });
  }, [subscribe, refreshUnread]);

  useEffect(() => {
    if (activeId) localStorage.setItem("active_channel_id", activeId);
  }, [activeId]);

  useEffect(() => {
    if (channels.length === 0) return;
    const visible = channels.filter((c) => {
      const map = {
        schedule: "VIEW_SCHEDULE", archive: "VIEW_ARCHIVE",
        inventory: "VIEW_INVENTORY", chat: "VIEW_CHAT",
        notifications: "VIEW_NOTIFICATIONS",
        members: "MANAGE_MEMBERS", roles: "MANAGE_ROLES",
      };
      const p = map[c.type];
      return !p || user.is_owner || (user.permissions || []).includes(p);
    });
    if (!activeId || !visible.find((c) => c.id === activeId)) {
      setActiveId(visible[0]?.id || null);
    }
  }, [channels, activeId, user]);

  const active = channels.find((c) => c.id === activeId);

  const onSelect = (channel) => {
    setActiveId(channel.id);
    if (channel.type === "notifications") {
      setUnreadByType((p) => ({ ...p, notifications: 0 }));
    }
  };

  return (
    <div className="flex bg-app" data-testid="workspace" style={{ minHeight: "100vh" }}>
      <Sidebar
        active={activeId}
        onSelect={onSelect}
        channels={channels}
        unreadByType={unreadByType}
        onChannelsChange={loadChannels}
        mobileOpen={mobileSidebarOpen}
        onMobileClose={() => setMobileSidebarOpen(false)}
      />
      <main className="flex-1 min-w-0">
        <ChannelRouter channel={active} onMenu={() => setMobileSidebarOpen(true)} />
      </main>
    </div>
  );
}

function Shell() {
  const { user } = useAuth();
  const { t } = useLang();
  if (user === null) {
    return <div className="min-h-screen flex items-center justify-center bg-app text-tertiary-app">{t("loading")}</div>;
  }
  if (!user) return <LoginPage />;
  return (
    <WSProvider>
      <Workspace />
    </WSProvider>
  );
}

function App() {
  return (
    <ThemeProvider>
      <LangProvider>
        <AuthProvider>
          <ConfirmProvider>
            <Shell />
          </ConfirmProvider>
        </AuthProvider>
      </LangProvider>
    </ThemeProvider>
  );
}

export default App;
