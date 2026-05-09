// Date utilities for Monday-Sunday weeks
export function pad2(n) { return String(n).padStart(2, "0"); }

export function ymd(date) {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
}

export function parseYMD(s) {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function mondayIndex(date) {
  return (date.getDay() + 6) % 7; // Mon=0..Sun=6
}

export function startOfWeek(date) {
  const d = new Date(date);
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - mondayIndex(d));
  return d;
}

export function buildMonthWeeks(year, month) {
  const first = new Date(year, month - 1, 1);
  const last = new Date(year, month, 0);
  const start = startOfWeek(first);
  const end = startOfWeek(last);
  const weeks = [];
  let cursor = new Date(start);
  while (cursor <= end) {
    const w = [];
    for (let i = 0; i < 7; i++) {
      const d = new Date(cursor);
      d.setDate(d.getDate() + i);
      w.push(d);
    }
    weeks.push(w);
    cursor.setDate(cursor.getDate() + 7);
  }
  return weeks;
}

export function isSameMonth(date, year, month) {
  return date.getFullYear() === year && date.getMonth() + 1 === month;
}

export function isSameDay(a, b) {
  return a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();
}

// Compute minutes between HH:MM and HH:MM (handles overnight)
export function shiftMinutes(start, end) {
  if (!start || !end) return 0;
  try {
    const [sh, sm] = start.split(":").map(Number);
    const [eh, em] = end.split(":").map(Number);
    let s = sh * 60 + sm;
    let e = eh * 60 + em;
    if (e < s) e += 24 * 60;
    return Math.max(0, e - s);
  } catch {
    return 0;
  }
}

export function dayMinutes(h) {
  if (!h) return 0;
  return shiftMinutes(h.shift1_start, h.shift1_end) + shiftMinutes(h.shift2_start, h.shift2_end);
}

export function fmtHM(mins) {
  if (!mins) return "0h 00";
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return `${h}h ${pad2(m)}`;
}
