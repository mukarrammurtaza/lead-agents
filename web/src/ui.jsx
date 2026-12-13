import React, { useEffect, useState } from "react";

export const STATUS_LABEL = {
  new: "New",
  running: "Working",
  awaiting_reply: "Awaiting reply",
  needs_human: "Needs a person",
  booked: "Meeting booked",
  nurture: "Nurture",
  disqualified: "Disqualified",
  closed: "Closed",
  no_response: "No response",
  failed: "Failed",
};
// Pipeline order: where a lead is in the sale, left to right.
export const STAGES = ["running", "awaiting_reply", "booked", "needs_human", "nurture", "closed", "no_response", "disqualified"];

// "Wed 13 Jan" for a YYYY-MM-DD date.
export const shortDay = (iso) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });

export function seconds(s) {
  if (s == null) return "–";
  if (s < 90) return `${Math.round(s)} s`;
  if (s < 5400) return `${Math.round(s / 60)} min`;
  return `${Math.round(s / 3600)} h`;
}

export function usePolling(fn, deps, ms = 2000) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let alive = true;
    const tick = () =>
      fn()
        .then((d) => alive && (setData(d), setError(null)))
        .catch((e) => alive && setError(e.message));
    tick();
    const t = setInterval(tick, ms);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, deps);
  return [data, error];
}

export function useTheme() {
  // ?theme=dark in the URL wins (used by tools/screenshots.sh), then the saved choice, then light.
  const [theme, setTheme] = useState(() => new URLSearchParams(location.search).get("theme") || localStorage.getItem("theme") || "light");
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("theme", theme);
  }, [theme]);
  return [theme, () => setTheme(theme === "light" ? "dark" : "light")];
}

const stageClass = (s) => `s-${s === "new" ? "running" : s}`;

export function StatusBadge({ status }) {
  return (
    <span className={`badge ${stageClass(status)}`}>
      <span className="dot" />
      {STATUS_LABEL[status] || status}
    </span>
  );
}

export function Dot({ status }) {
  return <span className={`dot s ${stageClass(status)}`} />;
}

const PALETTE = ["#1f5f8b", "#7c3aed", "#0f766e", "#c2410c", "#be185d", "#4338ca", "#15803d", "#a16207"];
export function Avatar({ name, large }) {
  const initials = (name || "?").split(/\s+/).map((w) => w[0]).slice(0, 2).join("").toUpperCase();
  let h = 0;
  for (const ch of name || "") h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return <span className={`avatar ${large ? "lg" : ""}`} style={{ background: PALETTE[h % PALETTE.length] }}>{initials}</span>;
}

export function Fit({ band, score }) {
  if (!band) return <span className="muted">–</span>;
  return (
    <span className="fit">
      <span className="score">{score ?? ""}</span>
      <span className="fit-bar"><i className={`fill-${band}`} style={{ width: `${score ?? 0}%` }} /></span>
      <span className={`band band-${band}`}>{band}</span>
    </span>
  );
}

export function Band({ band }) {
  return band ? <span className={`band band-${band}`}>{band}</span> : null;
}

// Small inline icons (Lucide shapes), so there is no icon dependency.
const P = {
  check: "M20 6 9 17l-5-5",
  x: "M18 6 6 18M6 6l12 12",
  alert: "M12 9v4m0 4h.01M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  shield: "M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10zm-3-10 2 2 4-4",
  users: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zm13 10v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8",
  clock: "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z",
  calendar: "M8 2v4m8-4v4M3 10h18M5 4h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z",
  hand: "M18 11V6a2 2 0 0 0-4 0v5m0-1V4a2 2 0 0 0-4 0v6m0 0V6a2 2 0 0 0-4 0v8l-1.5-1.5a2 2 0 0 0-3 2.6L9 21h9a3 3 0 0 0 3-3v-7a2 2 0 0 0-3 0",
  chevron: "m9 18 6-6-6-6",
  back: "m15 18-6-6 6-6",
  moon: "M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z",
  sun: "M12 3v1m0 16v1m9-9h-1M4 12H3m15.4-6.4-.7.7M6.3 17.7l-.7.7m12.8 0-.7-.7M6.3 6.3l-.7-.7M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0z",
  mail: "M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zm18 2-10 7L2 6",
  spark: "M12 3v3m0 12v3M3 12h3m12 0h3M5.6 5.6l2.1 2.1m8.6 8.6 2.1 2.1m0-12.8-2.1 2.1m-8.6 8.6-2.1 2.1",
};
export function Icon({ name, size = 16, stroke = 2 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={stroke}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={P[name]} />
    </svg>
  );
}

export function Proof({ total, failed, verified }) {
  if (!total) return <span className="muted">–</span>;
  if (failed)
    return <span className="proof bad"><Icon name="x" size={14} stroke={2.5} />{failed} claim caught</span>;
  return <span className="proof ok"><Icon name="check" size={14} stroke={2.5} />{verified} verified</span>;
}
