import React, { useEffect, useState } from "react";
import {
  CalendarDays, Boxes, MessageSquare, Bell, Shield, Users, Archive,
  LogOut, Sun, Moon, Sparkles, Pencil, Check, X,
} from "lucide-react";
import { useAuth } from "../contexts/AuthContext";
import { useLang } from "../contexts/LangContext";
import { useTheme } from "../contexts/ThemeContext";
import { useWS } from "../contexts/WSContext";
import api from "../lib/api";
import ProfileModal from "./ProfileModal";

const TYPE_PERM = {
  schedule: "VIEW_SCHEDULE",
  archive: "VIEW_ARCHIVE",
  inventory: "VIEW_INVENTORY",
  chat: "VIEW_CHAT",
  notifications: "VIEW_NOTIFICATIONS",
  members: "MANAGE_MEMBERS",
  roles: "MANAGE_ROLES",
};

const TYPE_ICON = {
  schedule: CalendarDays,
  archive: Archive,
  inventory: Boxes,
  chat: MessageSquare,
  notifications: Bell,
  members: Users,
  roles: Shield,
};

const TYPE_TKEY = {
  schedule: "chSchedule",
  archive: "chArchive",
  chat: "chChat",
  notifications: "chNotifications",
  members: "chMembers",
  roles: "chRoles",
};

const LANG_LABELS = { ar: "AR", fr: "FR", en: "EN" };

function ChannelItem({ channel, isActive, onSelect, label, badge, canRename, onRenamed }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(label);
  const [saving, setSaving] = useState(false);
  const Icon = TYPE_ICON[channel.type] || MessageSquare;

  useEffect(() => { setDraft(label); }, [label]);

  const save = async (e) => {
    e?.preventDefault?.();
    if (!draft || draft === label) { setEditing(false); return; }
    setSaving(true);
    try {
      await api.put(`/channels/${channel.id}`, { name: draft });
      onRenamed?.();
      setEditing(false);
    } finally {
      setSaving(false);
    }
  };

  if (editing) {
    return (
      <form onSubmit={save} className="flex items-center gap-1 px-2 py-1 rounded" style={{ backgroundColor: "var(--sidebar-active)" }}>
        <Icon size={14} className="text-white flex-shrink-0"/>
        <input
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={save}
          onKeyDown={(e) => { if (e.key === "Escape") { setEditing(false); setDraft(label); } }}
          className="bg-transparent text-white text-sm flex-1 min-w-0 outline-none"
        />
        <button type="submit" disabled={saving} className="text-white/70 hover:text-white p-1"><Check size={12}/></button>
        <button type="button" onClick={(e) => { e.preventDefault(); setEditing(false); setDraft(label); }} className="text-white/70 hover:text-white p-1"><X size={12}/></button>
      </form>
    );
  }

  return (
    <div className="group relative">
      <button
        data-testid={`channel-${channel.key || channel.type}`}
        className={`channel-item w-full text-start ${isActive ? "active" : ""}`}
        onClick={onSelect}
      >
        <Icon size={16} />
        <span className="truncate flex-1">{label}</span>
        {badge > 0 && (
          <span
            className="text-[10px] font-semibold px-1.5 py-0.5 rounded-full text-white tabular num-en"
            style={{ backgroundColor: "var(--red)" }}
            data-testid={`badge-${channel.type}`}
            lang="en"
          >
            {badge > 99 ? "99+" : badge}
          </span>
        )}
      </button>
      {canRename && (
        <button
          data-testid={`rename-channel-${channel.id}`}
          onClick={(e) => { e.stopPropagation(); setEditing(true); }}
          className="absolute end-1 top-1/2 -translate-y-1/2 opacity-0 group-hover:opacity-100 transition-opacity p-1 rounded"
          style={{ backgroundColor: "var(--sidebar-active)", color: "#fff" }}
          title="Rename"
        >
          <Pencil size={11}/>
        </button>
      )}
    </div>
  );
}

export default function Sidebar({ active, onSelect, channels, unreadByType, onChannelsChange, mobileOpen, onMobileClose }) {
  const { user, logout, can } = useAuth();
  const { t, lang, cycleLang, supported } = useLang();
  const { theme, toggleTheme } = useTheme();
  const { connected } = useWS();
  const [profileOpen, setProfileOpen] = useState(false);

  const canRename = can("MANAGE_CHANNELS");

  const channelsList = (channels || []).filter((c) => {
    const perm = TYPE_PERM[c.type];
    if (!perm) return true;
    return can(perm);
  });

  const renderLabel = (c) => {
    if (c.name && c.name !== c.key && c.name !== c.type) return c.name;
    if (c.type === "inventory") {
      if (c.key === "inventory_main") return t("chInventoryMain");
      if (c.key === "inventory_alt") return t("chInventoryAlt");
      return c.name;
    }
    const k = TYPE_TKEY[c.type];
    return k ? t(k) : c.name;
  };

  const initials = (user?.name || "?").charAt(0).toUpperCase();
  const nextLang = supported[(supported.indexOf(lang) + 1) % supported.length];

  const adminTypes = new Set(["members", "roles"]);
  const userChannels = channelsList.filter((c) => !adminTypes.has(c.type));
  const adminChannels = channelsList.filter((c) => adminTypes.has(c.type));

  const handleSelect = (c) => {
    onSelect(c);
    onMobileClose?.();
  };

  // Swipe handler (touch events) — close sidebar on swipe-left in LTR / swipe-right in RTL
  const touchStartX = React.useRef(null);
  const onTouchStart = (e) => { touchStartX.current = e.touches?.[0]?.clientX ?? null; };
  const onTouchEnd = (e) => {
    if (touchStartX.current == null) return;
    const endX = e.changedTouches?.[0]?.clientX ?? touchStartX.current;
    const dx = endX - touchStartX.current;
    const isRTL = document.documentElement.dir === "rtl";
    const closeDirection = isRTL ? dx > 60 : dx < -60;
    if (closeDirection && onMobileClose) onMobileClose();
    touchStartX.current = null;
  };

  return (
    <>
      {mobileOpen && <div className="mobile-backdrop lg:hidden" onClick={onMobileClose} data-testid="sidebar-backdrop"/>}
      <aside
        data-testid="sidebar"
        className={`bg-sidebar text-sidebar flex-shrink-0 w-72 flex flex-col mobile-drawer lg:!relative lg:!translate-x-0 lg:!transform-none lg:!shadow-none ${mobileOpen ? "open" : ""}`}
        style={{ minHeight: "100vh" }}
        onTouchStart={onTouchStart}
        onTouchEnd={onTouchEnd}
      >
      <div className="px-4 py-4 flex items-center gap-3 border-b" style={{ borderColor: "rgba(255,255,255,0.06)" }}>
        <div className="w-9 h-9 rounded-lg flex items-center justify-center flex-shrink-0" style={{ backgroundColor: "var(--primary)", color: "#fff" }}>
          <Sparkles size={16} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="font-display font-semibold text-white text-base truncate">{t("appName")}</div>
          <div className="text-[11px] flex items-center gap-1.5" style={{ color: "var(--sidebar-text)" }}>
            <span className="w-1.5 h-1.5 rounded-full" style={{ background: connected ? "#22c55e" : "#71717a" }} />
            {connected ? t("online") : t("offline")}
          </div>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto py-4 px-3 no-scrollbar">
        <div className="text-[11px] uppercase tracking-wider font-semibold mb-2 px-2" style={{ color: "var(--sidebar-text)" }}>
          {t("channels")}
        </div>
        <ul className="space-y-0.5">
          {userChannels.map((c) => (
            <li key={c.id}>
              <ChannelItem
                channel={c}
                isActive={active === c.id}
                onSelect={() => handleSelect(c)}
                label={renderLabel(c)}
                badge={unreadByType?.[c.type] || 0}
                canRename={canRename}
                onRenamed={onChannelsChange}
              />
            </li>
          ))}
        </ul>

        {adminChannels.length > 0 && (
          <>
            <div className="text-[11px] uppercase tracking-wider font-semibold mt-6 mb-2 px-2" style={{ color: "var(--sidebar-text)" }}>
              {user?.is_owner ? t("owner") : t("admin")}
            </div>
            <ul className="space-y-0.5">
              {adminChannels.map((c) => (
                <li key={c.id}>
                  <ChannelItem
                    channel={c}
                    isActive={active === c.id}
                    onSelect={() => handleSelect(c)}
                    label={renderLabel(c)}
                    badge={0}
                    canRename={canRename}
                    onRenamed={onChannelsChange}
                  />
                </li>
              ))}
            </ul>
          </>
        )}
      </div>

      <div className="p-3" style={{ backgroundColor: "rgba(0,0,0,0.25)" }}>
        <div className="flex items-center gap-3">
          <button
            data-testid="profile-open"
            onClick={() => setProfileOpen(true)}
            className="flex items-center gap-3 flex-1 min-w-0 text-start hover:opacity-80 transition-opacity"
          >
            {user?.avatar_url ? (
              <img src={(process.env.REACT_APP_BACKEND_URL || "") + user.avatar_url} alt="" className="w-9 h-9 rounded-full object-cover flex-shrink-0"/>
            ) : (
              <div className="w-9 h-9 rounded-full flex items-center justify-center font-semibold text-white flex-shrink-0" style={{ backgroundColor: "var(--primary)" }}>
                {initials}
              </div>
            )}
            <div className="min-w-0 flex-1">
              <div className="text-sm text-white font-medium truncate" data-testid="me-name">{user?.name}</div>
              <div className="text-[11px] truncate num-en" style={{ color: "var(--sidebar-text)" }} lang="en">
                @{user?.username}
              </div>
            </div>
          </button>
          <button data-testid="lang-toggle" className="channel-item !p-2.5 min-w-[36px] min-h-[36px] justify-center" onClick={cycleLang} title="Language">
            <span className="text-[10px] font-bold tracking-wider tabular num-en" lang="en">{LANG_LABELS[nextLang]}</span>
          </button>
          <button data-testid="theme-toggle" className="channel-item !p-2.5 min-w-[36px] min-h-[36px] justify-center" onClick={toggleTheme}>
            {theme === "dark" ? <Sun size={16} /> : <Moon size={16} />}
          </button>
          <button data-testid="logout-btn" className="channel-item !p-2.5 min-w-[36px] min-h-[36px] justify-center" onClick={logout} title={t("signOut")}>
            <LogOut size={16} />
          </button>
        </div>
      </div>

      <ProfileModal open={profileOpen} onClose={() => setProfileOpen(false)} />
    </aside>
    </>
  );
}
