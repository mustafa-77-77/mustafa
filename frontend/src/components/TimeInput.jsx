import React, { useEffect, useState } from "react";

/**
 * Custom 24-hour time input.
 * - Always Latin digits, NO AM/PM
 * - Opens numeric keyboard on mobile (inputMode='numeric')
 * - Cross-platform consistent
 * Value format: "HH:MM" (e.g. "09:00", "23:30")
 */
export default function TimeInput({ value, onChange, disabled, "data-testid": dataTestId, className = "" }) {
  const [h, setH] = useState("");
  const [m, setM] = useState("");

  useEffect(() => {
    if (value && /^\d{1,2}:\d{1,2}$/.test(value)) {
      const [hh, mm] = value.split(":");
      setH(hh.padStart(2, "0"));
      setM(mm.padStart(2, "0"));
    } else {
      setH("");
      setM("");
    }
  }, [value]);

  const emit = (newH, newM) => {
    if (newH === "" && newM === "") {
      onChange?.({ target: { value: "" } });
      return;
    }
    const hh = String(newH || "0").padStart(2, "0").slice(0, 2);
    const mm = String(newM || "0").padStart(2, "0").slice(0, 2);
    onChange?.({ target: { value: `${hh}:${mm}` } });
  };

  const onChangeH = (e) => {
    let v = e.target.value.replace(/\D/g, "").slice(0, 2);
    if (v && Number(v) > 23) v = "23";
    setH(v);
    emit(v, m);
  };

  const onChangeM = (e) => {
    let v = e.target.value.replace(/\D/g, "").slice(0, 2);
    if (v && Number(v) > 59) v = "59";
    setM(v);
    emit(h, v);
  };

  const onBlurH = () => {
    if (h.length === 1) {
      const v = h.padStart(2, "0");
      setH(v);
      emit(v, m);
    }
  };

  const onBlurM = () => {
    if (m.length === 1) {
      const v = m.padStart(2, "0");
      setM(v);
      emit(h, v);
    }
  };

  return (
    <div
      className={`input-base !py-1 !px-2 inline-flex items-center gap-1 num-en text-sm ${disabled ? "opacity-60" : ""} ${className}`}
      style={{ direction: "ltr", minWidth: 84 }}
      data-testid={dataTestId}
      lang="en"
    >
      <input
        type="text"
        inputMode="numeric"
        pattern="[0-9]*"
        autoComplete="off"
        maxLength={2}
        placeholder="HH"
        value={h}
        onChange={onChangeH}
        onBlur={onBlurH}
        disabled={disabled}
        className="bg-transparent border-0 outline-none text-center w-7 num-en"
        style={{ padding: 0, fontVariantNumeric: "tabular-nums lining-nums" }}
        lang="en"
      />
      <span className="text-tertiary-app">:</span>
      <input
        type="text"
        inputMode="numeric"
        pattern="[0-9]*"
        autoComplete="off"
        maxLength={2}
        placeholder="MM"
        value={m}
        onChange={onChangeM}
        onBlur={onBlurM}
        disabled={disabled}
        className="bg-transparent border-0 outline-none text-center w-7 num-en"
        style={{ padding: 0, fontVariantNumeric: "tabular-nums lining-nums" }}
        lang="en"
      />
    </div>
  );
}
