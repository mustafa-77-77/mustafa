import React, { createContext, useContext, useEffect, useState } from "react";
import dict from "../lib/i18n";

const LangContext = createContext(null);
const SUPPORTED = ["ar", "fr", "en"];
const RTL_LANGS = ["ar"];

function applyLang(lang) {
  document.documentElement.lang = lang;
  document.documentElement.dir = RTL_LANGS.includes(lang) ? "rtl" : "ltr";
  document.documentElement.setAttribute("data-lang", lang);
  try { localStorage.setItem("lang", lang); } catch (_) {}
}

export function LangProvider({ children }) {
  const [lang, setLangState] = useState(() => {
    const stored = (typeof window !== "undefined" && localStorage.getItem("lang")) || "ar";
    return SUPPORTED.includes(stored) ? stored : "ar";
  });

  useEffect(() => { applyLang(lang); }, [lang]);

  const setLang = (next) => {
    const v = SUPPORTED.includes(next) ? next : "ar";
    applyLang(v);
    setLangState(v);
  };

  const cycleLang = () => {
    const idx = SUPPORTED.indexOf(lang);
    setLang(SUPPORTED[(idx + 1) % SUPPORTED.length]);
  };

  // Keep backwards compat
  const toggleLang = cycleLang;

  const t = (key) => (dict[lang] && dict[lang][key]) ?? key;

  return (
    <LangContext.Provider value={{ lang, t, toggleLang, cycleLang, setLang, supported: SUPPORTED }}>
      {children}
    </LangContext.Provider>
  );
}

export const useLang = () => useContext(LangContext);
