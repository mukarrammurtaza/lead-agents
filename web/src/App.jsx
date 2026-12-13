import React, { useEffect, useMemo, useState } from "react";
import { api } from "./api.js";
import { Avatar, Dot, Fit, Icon, Proof, STAGES, STATUS_LABEL, StatusBadge, seconds, shortDay, usePolling, useTheme } from "./ui.jsx";
import LeadDetail from "./LeadDetail.jsx";
import NewLead from "./NewLead.jsx";
import Prospects from "./Prospects.jsx";

const TZ = "Europe/London";

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash || "#/");
  useEffect(() => {
    const on = () => setHash(window.location.hash || "#/");
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash;
}

function Kpis({ leads }) {
  const count = (s) => leads.filter((l) => l.status === s).length;
  const offered = leads.filter((l) => ["awaiting_reply", "booked", "closed", "no_response"].includes(l.status)).length;
  const verified = leads.reduce((a, l) => a + l.claims_verified, 0);
  const caught = leads.reduce((a, l) => a + l.claims_failed, 0);
  const human = count("needs_human");
  const [stats] = usePolling(api.stats, [], 5000);
  const s = stats || {};
  return (
    <div className="kpis">
      <div className="card kpi">
        <div className="label">Leads handled <span className="kpi-icon"><Icon name="users" size={14} /></span></div>
        <div className="value">{leads.length}</div>
        <div className="hint">{count("disqualified")} non-buyers filtered out, nothing sent</div>
      </div>
      <div className="card kpi ok">
        <div className="label">First reply <span className="kpi-icon"><Icon name="clock" size={14} /></span></div>
        <div className="value">{seconds(s.median_first_reply_s)}</div>
        <div className="hint">Median, enquiry to first email · {s.followed_up || 0} quiet leads followed up</div>
      </div>
      <div className="card kpi ok">
        <div className="label">Meetings booked <span className="kpi-icon"><Icon name="calendar" size={14} /></span></div>
        <div className="value">{count("booked")}<small> / {offered} offered</small></div>
        <div className="hint">{s.booked_after_follow_up ? `${s.booked_after_follow_up} of them after a follow-up` : "Booked from the lead's own reply"}</div>
      </div>
      <div className={`card kpi ${human ? "warn" : ""}`}>
        <div className="label">Needs a person <span className="kpi-icon"><Icon name="hand" size={14} /></span></div>
        <div className="value">{human}</div>
        <div className="hint">Stopped before anything was sent</div>
      </div>
      <div className="card kpi">
        <div className="label">Agent claims checked <span className="kpi-icon"><Icon name="shield" size={14} /></span></div>
        <div className="value">{verified + caught}</div>
        <div className="hint">
          <span className="c-ok">{verified} confirmed</span>
          {caught > 0 && <> · <span className="c-bad">{caught} false “done” caught</span></>}
        </div>
      </div>
    </div>
  );
}

function Pipeline({ leads, filter, setFilter }) {
  const by = {};
  for (const l of leads) {
    const s = l.status === "new" ? "running" : l.status;
    by[s] = (by[s] || 0) + 1;
  }
  const stages = STAGES.filter((s) => by[s]);
  return (
    <div className="card pipeline">
      <div className="pipeline-head">
        <span className="section-label">Pipeline</span>
        <span className="muted small">Click a stage to filter</span>
      </div>
      <div className="stack">
        {stages.map((s) => <span key={s} className={`seg s-${s}`} style={{ flex: by[s] }} title={`${STATUS_LABEL[s]}: ${by[s]}`} />)}
      </div>
      <div className="stages">
        <button className={`stage ${!filter ? "on" : ""}`} onClick={() => setFilter(null)}>All <b>{leads.length}</b></button>
        {stages.map((s) => (
          <button key={s} className={`stage ${filter === s ? "on" : ""}`} onClick={() => setFilter(filter === s ? null : s)}>
            <Dot status={s} /> {STATUS_LABEL[s]} <b>{by[s]}</b>
          </button>
        ))}
      </div>
    </div>
  );
}

function Leads() {
  const [leads, error] = usePolling(api.leads, []);
  const [filter, setFilter] = useState(null);
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    if (!leads) return [];
    const needle = q.trim().toLowerCase();
    return leads.filter((l) => (!filter || (l.status === "new" ? "running" : l.status) === filter)
      && (!needle || `${l.name} ${l.company} ${l.title}`.toLowerCase().includes(needle)));
  }, [leads, filter, q]);
  if (error) return <div className="card empty">Can't reach the API: {error}</div>;
  if (!leads) return <div className="card empty">Loading…</div>;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Inbound leads</h1>
          <p>Each lead is researched, answered and booked by agents. Every claim they make is checked before it counts.</p>
        </div>
      </div>
      {leads.length > 0 && <Kpis leads={leads} />}
      {leads.length > 0 && <Pipeline leads={leads} filter={filter} setFilter={setFilter} />}
      <div className="card table-card">
        <div className="table-toolbar">
          <b>{filter ? STATUS_LABEL[filter] : "All leads"} <span className="muted">{shown.length}</span></b>
          <input className="search" placeholder="Search name or company" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        {!leads.length ? (
          <div className="empty">
            <p>No leads yet.</p>
            <a className="btn" href="#/new">Add a lead</a>
          </div>
        ) : (
          <table className="leads">
            <thead>
              <tr><th>Lead</th><th>Fit</th><th>Status</th><th>Checked</th><th /></tr>
            </thead>
            <tbody>
              {shown.map((l) => (
                <tr key={l.id} onClick={() => (window.location.hash = `#/lead/${l.id}`)}>
                  <td>
                    <div className="who">
                      <Avatar name={l.name} />
                      <div>
                        <div className="name">{l.name}</div>
                        <div className="sub">{[l.title, l.company].filter(Boolean).join(" · ") || l.email}</div>
                      </div>
                    </div>
                  </td>
                  <td><Fit band={l.fit_band} score={l.fit_score} /></td>
                  <td>
                    <StatusBadge status={l.status} />
                    {l.status_reason && l.status !== "booked" && <div className="reason" title={l.status_reason}>{l.status_reason}</div>}
                    {l.next_follow_up && <div className="reason">{l.follow_ups < 2 ? `Follow-up ${l.follow_ups + 1}` : "Closes"} on {shortDay(l.next_follow_up)} if no reply</div>}
                  </td>
                  <td><Proof total={l.claims_total} failed={l.claims_failed} verified={l.claims_verified} /></td>
                  <td className="chev"><Icon name="chevron" /></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

// ---- calendar: a work-week grid, 9:00 to 17:00 UK time ----
const START_H = 9, END_H = 17, ROW = 64;
const ymd = (d) => d.toLocaleDateString("en-CA", { timeZone: TZ });
const hourOf = (iso) => {
  const p = new Intl.DateTimeFormat("en-GB", { hour: "numeric", minute: "numeric", hour12: false, timeZone: TZ }).formatToParts(new Date(iso));
  return Number(p.find((x) => x.type === "hour").value) + Number(p.find((x) => x.type === "minute").value) / 60;
};
const hhmm = (iso) => new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ });

function Calendar() {
  const [events] = usePolling(api.calendar, [], 5000);
  const [week, setWeek] = useState(() => Number((window.location.hash.match(/week=(\d)/) || [])[1] || 0));
  const monday = useMemo(() => {
    const d = new Date();
    d.setHours(12, 0, 0, 0);
    d.setDate(d.getDate() - ((d.getDay() + 6) % 7) + 7 * week);
    return d;
  }, [week]);
  const days = [0, 1, 2, 3, 4].map((i) => new Date(monday.getTime() + i * 86400000));
  const today = ymd(new Date());
  const meetings = (events || []).filter((e) => e.attendee_email).length;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Sales calendar</h1>
          <p>What the booking agent reads and writes, in UK time. {meetings} meetings booked by agents; grey blocks are existing commitments.</p>
        </div>
        <div className="week-nav">
          {["This week", "Next week", "In 2 weeks"].map((t, i) => (
            <button key={t} className={`btn ${week === i ? "" : "ghost"}`} onClick={() => setWeek(i)}>{t}</button>
          ))}
        </div>
      </div>
      <div className="card" style={{ overflow: "hidden" }}>
        <div className="week">
          <div className="dayhead" style={{ borderLeft: 0 }} />
          {days.map((d) => (
            <div key={ymd(d)} className={`dayhead ${ymd(d) === today ? "today" : ""}`}>
              <span className="muted">{d.toLocaleDateString("en-GB", { weekday: "short", timeZone: TZ })}</span>
              <b>{d.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: TZ })}</b>
            </div>
          ))}
          <div className="hours">
            {Array.from({ length: END_H - START_H }, (_, i) => <div key={i}>{String(START_H + i).padStart(2, "0")}:00</div>)}
          </div>
          {days.map((d) => (
            <div key={ymd(d)} className="daycol" style={{ height: ROW * (END_H - START_H) }}>
              {(events || []).filter((e) => ymd(new Date(e.start)) === ymd(d)).map((e) => {
                const top = Math.max(0, hourOf(e.start) - START_H) * ROW;
                const h = Math.max(22, (Math.min(END_H, hourOf(e.end)) - Math.max(START_H, hourOf(e.start))) * ROW - 3);
                return (
                  <div key={e.id} className={`ev ${e.attendee_email ? "meeting" : "busy"}`} style={{ top, height: h }}>
                    <span className="ev-time">{hhmm(e.start)}</span> {e.attendee_email ? e.title.replace(/^Intro call:\s*/i, "").replace(/\s*\(.*\)$/, "") : e.title}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}

// ---- measured results (eval/run_eval.py) ----
const HERO = { claims: "c-ok", bookings: "c-brand", outcome: "c-brand", faults: "c-bad" };
const HERO_HINT = {
  outcome: "Offer a call, nurture, say nothing, or ask a person",
  bookings: "Right slot from free-text replies; declines and out-of-office not booked",
  claims: "Every email, booking and CRM update confirmed in the real system",
  faults: "Integrations that said “done” but did nothing, caught every time",
};
function Results() {
  const [r, error] = usePolling(api.evalResults, [], 30000);
  if (error) return <div className="card empty">No eval results yet. Run <code>python -m eval.run_eval</code>.</div>;
  if (!r) return <div className="card empty">Loading…</div>;
  const hero = ["outcome", "bookings", "claims", "faults"].map((k) => r.measures.find((m) => m.key === k)).filter(Boolean);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Measured results</h1>
          <p>{r.leads} fictional leads with known right answers, run end to end on a local model ({r.model}), no paid API. {r.minutes} minutes for the whole set.</p>
        </div>
      </div>
      <div className="results-hero">
        {hero.map((m) => (
          <div key={m.key} className="card big">
            <div className={`n ${HERO[m.key]}`}>{m.got}<small> / {m.of}</small></div>
            <div className="t">{m.label.replace(/\s*\(.*\)$/, "").replace(/"([^"]*)"/g, "“$1”")}</div>
            <div className="h">{HERO_HINT[m.key]}</div>
          </div>
        ))}
      </div>
      <div className="card">
        <div className="table-toolbar"><b>Every measure</b><span className="muted small">From eval/results/latest.json</span></div>
        {r.measures.map((m) => (
          <div key={m.key} className="measure">
            <span>{m.label.replace(/"([^"]*)"/g, "“$1”")}</span>
            {m.text ? <span /> : <span className="track"><i style={{ width: `${(100 * m.got) / (m.of || 1)}%`, background: m.got === m.of ? "var(--ok)" : "var(--brand)" }} /></span>}
            <span className="v">{m.text || `${m.got} / ${m.of}`}</span>
          </div>
        ))}
      </div>
      <p className="footer-note">Fictional companies and people only. Misses are listed in the README with their reasons.</p>
    </>
  );
}

// One page failing to render shouldn't blank the whole app; keyed on the route, so navigating away resets it.
class ErrorBoundary extends React.Component {
  state = { error: null };
  static getDerivedStateFromError(error) {
    return { error };
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="card empty">
        <p>This page hit an error: {String(this.state.error.message || this.state.error)}</p>
        <button className="btn" onClick={() => location.reload()}>Reload</button>
      </div>
    );
  }
}

export default function App() {
  const hash = useHashRoute();
  const [theme, toggle] = useTheme();
  const leadMatch = hash.match(/^#\/lead\/(\d+)/);
  let page;
  if (leadMatch) page = <LeadDetail id={Number(leadMatch[1])} />;
  else if (hash.startsWith("#/new")) page = <NewLead />;
  else if (hash.startsWith("#/calendar")) page = <Calendar />;
  else if (hash.startsWith("#/results")) page = <Results />;
  else if (hash.startsWith("#/find")) page = <Prospects />;
  else page = <Leads />;
  const tab = (h, label) => {
    const on = h === "#/" ? hash === "#/" || hash === "" || !!leadMatch : hash.startsWith(h);
    return <a href={h} className={on ? "active" : ""}>{label}</a>;
  };
  useEffect(() => {
    // Braces matter: newer Chrome returns a Promise from scrollTo, and React would call it as the cleanup.
    window.scrollTo(0, 0);
  }, [hash]);
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <a href="#/" className="logo">
            <span className="logo-mark"><Icon name="mail" size={15} stroke={2.2} /></span>
            <b>Lead Agents</b>
            <span>inbound lead → research → reply → booked call</span>
          </a>
          <nav className="nav">
            {tab("#/", "Leads")}
            {tab("#/find", "Find clients")}
            {tab("#/calendar", "Calendar")}
            {tab("#/results", "Results")}
            <a href="#/new" className="new">+ New lead</a>
            <button className="icon-btn" onClick={toggle} title="Toggle theme" aria-label="Toggle theme">
              <Icon name={theme === "light" ? "moon" : "sun"} size={15} />
            </button>
          </nav>
        </div>
      </header>
      <main><ErrorBoundary key={hash}>{page}</ErrorBoundary></main>
    </>
  );
}
