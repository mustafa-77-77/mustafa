import React, { useState, useRef } from "react";
import { X, Camera, KeyRound, User as UserIcon } from "lucide-react";
import api from "../lib/api";
import { useLang } from "../contexts/LangContext";
import { useAuth } from "../contexts/AuthContext";

export default function ProfileModal({ open, onClose }) {
  const { t } = useLang();
  const { user, refresh } = useAuth();
  const [name, setName] = useState(user?.name || "");
  const [username, setUsername] = useState(user?.username || "");
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [avatar, setAvatar] = useState(user?.avatar_url || "");
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const fileRef = useRef(null);

  React.useEffect(() => {
    setName(user?.name || "");
    setUsername(user?.username || "");
    setAvatar(user?.avatar_url || "");
    setCurrentPw("");
    setNewPw("");
    setError("");
  }, [user, open]);

  if (!open) return null;

  const onPickAvatar = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      const { data } = await api.post("/upload/avatar", fd, { headers: { "Content-Type": "multipart/form-data" } });
      setAvatar(data.url);
      await refresh();
    } finally {
      setUploading(false);
    }
  };

  const submit = async () => {
    setSaving(true);
    setError("");
    try {
      const body = { name, username, avatar_url: avatar };
      if (newPw) {
        body.password = newPw;
        body.current_password = currentPw;
      }
      await api.put("/auth/me", body);
      await refresh();
      onClose();
    } catch (e) {
      const d = e?.response?.data?.detail;
      setError(typeof d === "string" ? d : "Error");
    } finally {
      setSaving(false);
    }
  };

  const initials = (name || "?").charAt(0).toUpperCase();

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" data-testid="profile-modal">
      <div className="absolute inset-0 bg-black/60" onClick={onClose}/>
      <div className="card-base relative z-10 w-full max-w-md p-6 max-h-[90vh] overflow-y-auto">
        <div className="flex items-center mb-5">
          <h4 className="font-display text-lg font-semibold flex items-center gap-2"><UserIcon size={18}/>{t("accountSettings")}</h4>
          <button onClick={onClose} className="ms-auto btn-ghost !p-2"><X size={16}/></button>
        </div>

        {/* Avatar */}
        <div className="flex flex-col items-center mb-5">
          <div className="relative">
            {avatar ? (
              <img src={(process.env.REACT_APP_BACKEND_URL || "") + avatar} alt="" className="w-24 h-24 rounded-full object-cover border-4" style={{ borderColor: "var(--surface)" }}/>
            ) : (
              <div className="w-24 h-24 rounded-full flex items-center justify-center font-display text-3xl text-white" style={{ backgroundColor: "var(--primary)" }}>
                {initials}
              </div>
            )}
            <button
              data-testid="avatar-upload-btn"
              onClick={() => fileRef.current?.click()}
              className="absolute bottom-0 end-0 w-8 h-8 rounded-full flex items-center justify-center text-white shadow"
              style={{ backgroundColor: "var(--primary)" }}
              title={t("uploadAvatar")}
            >
              <Camera size={14}/>
            </button>
            <input ref={fileRef} data-testid="avatar-input" type="file" accept="image/*" className="hidden" onChange={onPickAvatar}/>
          </div>
          {uploading && <div className="text-xs text-tertiary-app mt-2">{t("loading")}</div>}
        </div>

        <div className="space-y-3">
          <div>
            <label className="block text-sm font-medium mb-1">{t("fullName")}</label>
            <input data-testid="profile-name" className="input-base" value={name} onChange={(e) => setName(e.target.value)}/>
          </div>
          <div>
            <label className="block text-sm font-medium mb-1">{t("username")}</label>
            <input data-testid="profile-username" className="input-base num-ltr" value={username} onChange={(e) => setUsername(e.target.value)} autoCapitalize="none"/>
          </div>
          <div className="pt-3 border-t" style={{ borderColor: "var(--border)" }}>
            <h5 className="font-medium mb-2 flex items-center gap-2"><KeyRound size={14}/>{t("changePassword")}</h5>
            <div className="space-y-2">
              <input data-testid="profile-current-pw" className="input-base" type="password" placeholder={t("currentPassword")} value={currentPw} onChange={(e) => setCurrentPw(e.target.value)}/>
              <input data-testid="profile-new-pw" className="input-base" type="password" placeholder={t("newPassword")} value={newPw} onChange={(e) => setNewPw(e.target.value)}/>
            </div>
          </div>
          {error && (
            <div className="text-sm px-3 py-2 rounded" style={{ backgroundColor: "var(--red-bg)", color: "var(--red)" }}>{error}</div>
          )}
        </div>

        <div className="flex gap-2 mt-5">
          <button onClick={onClose} className="btn-ghost flex-1">{t("cancel")}</button>
          <button data-testid="profile-save" onClick={submit} disabled={saving} className="btn-primary flex-1">
            {saving ? t("saving") : t("saveChanges")}
          </button>
        </div>
      </div>
    </div>
  );
}
