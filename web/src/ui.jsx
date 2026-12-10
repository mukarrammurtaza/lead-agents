import React, { useEffect, useState } from "react";

export const STATUS_LABEL = {
  new: "New",
  running: "Running",
  awaiting_reply: "Awaiting reply",
  needs_human: "Needs a human",
  booked: "Meeting booked",
  nurture: "Nurture",
  disqualified: "Disqualified",
  closed: "Closed",
  failed: "Failed",
};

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

export function Pill({ kind, children }) {
  return <span className={`pill pill-${kind}`}>{children}</span>;
}

export function Band({ band, score }) {
  if (!band) return <span className="muted">–</span>;
  return (
    <span className={`band band-${band}`}>
      {band}
      {score != null && <b>{score}</b>}
    </span>
  );
}

