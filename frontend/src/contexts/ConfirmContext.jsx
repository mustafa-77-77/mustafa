import React, { createContext, useCallback, useContext, useState } from "react";
import { AlertTriangle, X } from "lucide-react";

const ConfirmContext = createContext(null);

export function ConfirmProvider({ children }) {
  const [state, setState] = useState({ open: false, message: "", title: "", danger: true, resolve: null });

  const confirm = useCallback((message, opts = {}) => {
    return new Promise((resolve) => {
      setState({
        open: true,
        message: message || "",
        title: opts.title || "",
        danger: opts.danger !== false,
        confirmLabel: opts.confirmLabel,
        cancelLabel: opts.cancelLabel,
        resolve,
      });
    });
  }, []);

  const close = (val) => {
    if (state.resolve) state.resolve(val);
    setState((s) => ({ ...s, open: false, resolve: null }));
  };

  return (
    <ConfirmContext.Provider value={{ confirm }}>
      {children}
      {state.open && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center p-4"
          data-testid="confirm-modal"
        >
          <div className="absolute inset-0 bg-black/60" onClick={() => close(false)} />
          <div
            className="card-base relative z-10 w-full max-w-sm p-6"
            role="dialog"
            aria-modal="true"
          >
            <div className="flex items-start gap-3">
              {state.danger && (
                <div
                  className="w-10 h-10 rounded-full flex items-center justify-center flex-shrink-0"
                  style={{ backgroundColor: "var(--red-bg)", color: "var(--red)" }}
                >
                  <AlertTriangle size={18} />
                </div>
              )}
              <div className="flex-1 min-w-0">
                {state.title && (
                  <h4 className="font-display text-base font-semibold mb-1">{state.title}</h4>
                )}
                <p className="text-sm text-secondary-app">{state.message}</p>
              </div>
              <button
                data-testid="confirm-close"
                onClick={() => close(false)}
                className="btn-ghost !p-2 -mt-1 -me-1"
              >
                <X size={14} />
              </button>
            </div>
            <div className="flex gap-2 mt-5">
              <button
                data-testid="confirm-cancel"
                onClick={() => close(false)}
                className="btn-ghost flex-1"
              >
                {state.cancelLabel || "Cancel"}
              </button>
              <button
                data-testid="confirm-yes"
                onClick={() => close(true)}
                className={state.danger ? "btn-danger flex-1" : "btn-primary flex-1"}
              >
                {state.confirmLabel || "Confirm"}
              </button>
            </div>
          </div>
        </div>
      )}
    </ConfirmContext.Provider>
  );
}

export const useConfirm = () => {
  const ctx = useContext(ConfirmContext);
  if (!ctx) {
    // Fallback if provider missing
    return {
      confirm: async (msg) => window.confirm(msg),
    };
  }
  return ctx;
};
