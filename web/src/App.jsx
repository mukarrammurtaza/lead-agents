import React, { useEffect, useState } from "react";
import { api } from "./api.js";
import { Band, Pill, STATUS_LABEL, usePolling } from "./ui.jsx";
import LeadDetail from "./LeadDetail.jsx";
import NewLead from "./NewLead.jsx";

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash || "#/");
  useEffect(() => {
    const on = () => setHash(window.location.hash || "#/");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

function Stats() {
  const [s] = usePolling(api.stats, [], 4000);
  if (!s) return null;
  const by = s.leads_by_status || {};
  const total = Object.values(by).reduce((a, b) => a + b, 0);
  const claims = s.claims_verified + s.claims_failed;
  return (
    <div className="stats">
      <div><span>Leads</span><b>{total}</b></div>
      <div><span>Meetings booked</span><b>{by.booked || 0}</b></div>
      <div><span>Awaiting reply</span><b>{by.awaiting_reply || 0}</b></div>
      <div className={by.needs_human ? "warn" : ""}><span>Needs a human</span><b>{by.needs_human || 0}</b></div>
      <div className={s.claims_failed ? "bad" : "good"}>
        <span>Claims verified</span>
        <b>{s.claims_verified} / {claims}</b>
      </div>
      <div><span>Model</span><b className="small">{s.model}</b></div>
    </div>
  );
}

function LeadList() {
  const [leads, error] = usePolling(api.leads, []);
  if (error) return <p className="error">Can't reach the API: {error}</p>;
  if (!leads) return <p className="muted">Loading…</p>;
  if (!leads.length)
    return (
      <div className="empty">
        <p>No leads yet.</p>
        <a className="button" href="#/new">Add a lead</a>
      </div>
    );
  return (
    <table className="leads">
      <thead>
        <tr>
          <th>Lead</th>
          <th>Fit</th>
          <th>Status</th>
          <th>Checked results</th>
        </tr>
      </thead>
      <tbody>
        {leads.map((l) => (
          <tr key={l.id} onClick={() => (window.location.hash = `#/lead/${l.id}`)}>
            <td>
              <div className="name">{l.name}</div>
              <div className="muted">{[l.title, l.company].filter(Boolean).join(", ")}</div>
            </td>
            <td><Band band={l.fit_band} score={l.fit_score} /></td>
            <td>
              <Pill kind={l.status}>{STATUS_LABEL[l.status] || l.status}</Pill>
              <div className="muted reason">{l.status_reason}</div>
            </td>
            <td>
              {l.claims_total === 0 ? (
                <span className="muted">–</span>
              ) : l.claims_failed ? (
                <span className="claim-bad">✕ {l.claims_failed} unverified</span>
              ) : (
                <span className="claim-ok">✓ {l.claims_verified} verified</span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Calendar() {
  const [events] = usePolling(api.calendar, [], 5000);
  if (!events) return <p className="muted">Loading…</p>;
  const days = {};
  for (const e of events) {
    const d = new Date(e.start).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "Europe/London" });
    (days[d] = days[d] || []).push(e);
  }
  const t = (iso) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/London" });
  return (
    <div className="calendar">
      <p className="muted">The sales calendar the booking agent reads and writes (UK time). Grey blocks are existing commitments.</p>
      {Object.entries(days).map(([day, evs]) => (
        <section key={day}>
          <h3>{day}</h3>
          {evs.map((e) => (
            <div key={e.id} className={`event ${e.attendee_email ? "meeting" : "busy"}`}>
              <span className="time">{t(e.start)}–{t(e.end)}</span> {e.title}
              {e.attendee_email && <span className="muted"> · {e.attendee_email}</span>}
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}

export default function App() {
  const hash = useHashRoute();
  const leadMatch = hash.match(/^#\/lead\/(\d+)/);
  let page;
  if (leadMatch) page = <LeadDetail id={Number(leadMatch[1])} />;
  else if (hash.startsWith("#/new")) page = <NewLead />;
  else if (hash.startsWith("#/calendar")) page = <Calendar />;
  else page = <LeadList />;
  const tab = (h, label) => (
    <a href={h} className={(h === "#/" ? hash === "#/" || leadMatch : hash.startsWith(h)) ? "active" : ""}>{label}</a>
  );
  return (
    <div className="app">
      <header>
        <div className="brand">
          <b>Lead agents</b>
          <span className="muted">research → reply → booking, every claim checked</span>
        </div>
        <nav>
          {tab("#/", "Leads")}
          {tab("#/calendar", "Calendar")}
          {tab("#/new", "+ New lead")}
        </nav>
      </header>
      <Stats />
      <main>{page}</main>
    </div>
  );
}
