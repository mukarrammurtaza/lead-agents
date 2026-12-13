import React, { useState } from "react";
import { api } from "./api.js";
import { Avatar, Band, Icon, StatusBadge, shortDay, usePolling } from "./ui.jsx";

const TZ = "Europe/London";
const fmtMs = (ms) => (ms == null ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
const CLAIM_TEXT = {
  email_sent: "Email sent",
  meeting_booked: "Meeting booked",
  crm_updated: "CRM updated",
};
const AGENT = { research: "Research agent", followup: "Follow-up agent", booking: "Booking agent", chaser: "Chaser agent" };

function Caught({ lead }) {
  const bad = lead.claims.filter((c) => !c.verified);
  if (!bad.length) return null;
  const c = bad[0];
  return (
    <div className="alert bad">
      <span className="alert-icon"><Icon name="shield" size={18} /></span>
      <div>
        <b>Caught a false “done”: the {AGENT[c.agent]?.toLowerCase() || c.agent} reported “{CLAIM_TEXT[c.kind]?.toLowerCase() || c.kind}”, but it didn't happen.</b>
        <p>{c.evidence} So the lead stopped here for a person, instead of carrying on as if it had worked.</p>
      </div>
    </div>
  );
}

function Checks({ claims }) {
  if (!claims.length) return <p className="muted small">Nothing claimed yet.</p>;
  return (
    <ul className="checks">
      {claims.map((c) => (
        <li key={c.id} className={c.verified ? "ok" : "bad"}>
          <span className="check-icon"><Icon name={c.verified ? "check" : "x"} size={13} stroke={3} /></span>
          <div>
            <div className="claim">{CLAIM_TEXT[c.kind] || c.kind} <span className="muted" style={{ fontWeight: 400 }}>· {AGENT[c.agent] || c.agent}</span></div>
            <div className="evidence">{c.evidence}</div>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Ring({ score, band }) {
  const r = 48, c = 2 * Math.PI * r, color = { hot: "var(--hot)", warm: "#d4a017", cold: "var(--cold)" }[band] || "var(--brand)";
  return (
    <div className="ring">
      <svg width="112" height="112">
        <circle cx="56" cy="56" r={r} fill="none" stroke="var(--line-2)" strokeWidth="10" />
        <circle cx="56" cy="56" r={r} fill="none" stroke={color} strokeWidth="10" strokeLinecap="round"
          strokeDasharray={`${(c * (score || 0)) / 100} ${c}`} />
      </svg>
      <div className="center"><div><b>{score ?? "–"}</b><span className="muted small">fit / 100</span></div></div>
    </div>
  );
}

function Research({ research }) {
  if (!research) return <p className="muted">Not researched yet.</p>;
  const c = research.company;
  const read = research.read || {};
  return (
    <>
      {c ? (
        <div className="company-line">
          <span className="tag"><b>{c.name}</b></span>
          {c.industry && <span className="tag">{c.industry.replace(/_/g, " ")}</span>}
          {c.employees && <span className="tag">{c.employees} employees</span>}
          {(c.country || c.region) && <span className="tag">{c.country || c.region}</span>}
          <span className="tag muted">matched by {c.matched_by?.replace(/_/g, " ")}</span>
        </div>
      ) : (
        <p className="muted">Company not found in the lookup, so nothing was assumed about it.</p>
      )}
      {research.breakdown?.length > 0 ? (
        <div className="score-wrap">
          <Ring score={research.score} band={research.band} />
          <div className="criteria">
            {research.breakdown.filter((p) => p.max).map((p, i) => (
              <div key={i} className="crit">
                <span className="name">{p.criterion}</span>
                <span className="track"><i style={{ width: `${Math.min(100, (100 * p.points) / p.max)}%` }} /></span>
                <span className="pts">{p.points}</span>
                <span className="why">{p.reason}</span>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <p>{research.reason}</p>
      )}
      {research.breakdown?.reduce((a, p) => a + p.points, 0) > 100 && (
        <p className="small muted" style={{ margin: "10px 0 0" }}>
          Points add up to {research.breakdown.reduce((a, p) => a + p.points, 0)}; the fit score is capped at 100.
        </p>
      )}
      {read.category && (
        <p className="read-line small">
          The model read this as <b>{read.category.replace(/_/g, " ")}</b>, need <b>{read.need}</b>, timeline <b>{read.timeline?.replace(/_/g, " ")}</b>.
          Code turned that into points; the model never sets the score.
        </p>
      )}
    </>
  );
}

function Emails({ lead }) {
  const m = lead.memory || {};
  if (lead.emails_error) return <p className="error">Mailbox unavailable: {lead.emails_error}</p>;
  if (!lead.emails.length && !m.followup?.draft) return <p className="muted">No emails. {lead.status === "disqualified" ? "Non-buyers get no reply." : ""}</p>;
  return (
    <>
      {lead.emails.map((e) => {
        const inbound = e.from === lead.email;
        return (
          <div key={e.id} className={`mail ${inbound ? "inbound" : "outbound"}`}>
            <div className="mail-head">
              <span><span className="dir">{inbound ? "From lead" : "Sent"}</span> · <b>{e.subject}</b></span>
              <span className="muted">{e.date ? new Date(e.date).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: TZ }) : ""}</span>
            </div>
            <pre className="mail-body">{e.text.trim()}</pre>
          </div>
        );
      })}
      {m.followup?.draft && (
        <div className="mail held">
          <div className="mail-head"><span><span className="dir">Held, not sent</span> · failed the fact check twice</span></div>
          <pre className="mail-body">{m.followup.draft}</pre>
        </div>
      )}
    </>
  );
}

function Step({ s, offset, total }) {
  const [open, setOpen] = useState(false);
  const left = total ? (100 * offset) / total : 0;
  const width = total ? (100 * (s.duration_ms || 0)) / total : 0;
  return (
    <>
      <div className={`wf-row ${s.ok ? "" : "bad"}`} onClick={() => setOpen(!open)}>
        <span className="muted num">{s.seq}</span>
        <span>{s.agent}</span>
        <span className={`kind k-${s.kind}`}>{s.kind}</span>
        <span className="nm" title={s.name}>{s.ok ? "" : "✕ "}{s.name}</span>
        <span className="wf-track"><i className={`i-${s.kind}`} style={{ left: `${left}%`, width: `${width}%` }} /></span>
        <span className="num muted" style={{ textAlign: "right" }}>{fmtMs(s.duration_ms)}</span>
        <span className="num muted tok" style={{ textAlign: "right" }}>{s.tokens_in + s.tokens_out || ""}</span>
      </div>
      {open && (
        <div className="wf-detail">
          <div><span className="section-label">Input</span><pre>{JSON.stringify(s.input, null, 2)}</pre></div>
          <div><span className="section-label">Output</span><pre>{JSON.stringify(s.output, null, 2)}</pre></div>
        </div>
      )}
    </>
  );
}

function Trace({ runs }) {
  if (!runs.length) return <p className="muted">No runs yet.</p>;
  return runs.map((r) => {
    const total = r.steps.reduce((a, s) => a + (s.duration_ms || 0), 0);
    let t = 0;
    return (
      <div key={r.id} className="run">
        <div className="run-head">
          <b>{r.trigger.replace(/_/g, " ")}</b>
          <span>{r.status}</span>
          <span>{fmtMs(r.duration_ms)}</span>
          <span>{r.tokens_in + r.tokens_out} tokens</span>
          <span>{r.steps.length} steps</span>
          {r.error && <span className="error">{r.error}</span>}
        </div>
        <div className="wf">
          {r.steps.map((s) => {
            const off = t;
            t += s.duration_ms || 0;
            return <Step key={s.seq} s={s} offset={off} total={total} />;
          })}
        </div>
      </div>
    );
  });
}

const REPLY_EXAMPLES = [
  "Option 2 works for me, thanks.",
  "None of those work, could we do Friday afternoon instead?",
  "Could we do Thursday at 2pm?",
  "Thanks, but we've decided not to go ahead.",
  "I am out of the office until next week with limited access to email.",
];

function Decide({ lead, caught }) {
  const [msg, setMsg] = useState(null);
  const run = (p) => p.then(() => setMsg("Sent back to the agents. This page updates as they work.")).catch((e) => setMsg(e.message));
  if (lead.status !== "needs_human") return null;
  return (
    <div className="alert warn">
      <span className="alert-icon"><Icon name="hand" size={18} /></span>
      <div style={{ flex: 1 }}>
        <b>Waiting for a person</b>
        <p>{caught ? "Check what happened above, then choose how this lead continues." : lead.status_reason}</p>
        <div className="buttons">
          {["hot", "warm", "cold"].map((b) => (
            <button key={b} className="btn ghost" onClick={() => run(api.decide(lead.id, { outcome: "scored", band: b }))}>Treat as {b}</button>
          ))}
          <button className="btn ghost" onClick={() => run(api.decide(lead.id, { outcome: "disqualified" }))}>Disqualify</button>
        </div>
        {msg && <p className="small" style={{ marginTop: 8 }}>{msg}</p>}
      </div>
    </div>
  );
}

function ReplyBox({ lead }) {
  const [text, setText] = useState(REPLY_EXAMPLES[0]);
  const [fault, setFault] = useState(false);
  const [msg, setMsg] = useState(null);
  const run = (p) => p.then(() => setMsg("Started. This page updates as the agents work.")).catch((e) => setMsg(e.message));
  if (lead.status !== "awaiting_reply") return null;
  return (
    <div className="card card-pad">
      <h3>Try a reply from the lead</h3>
      <div className="chips">
        {REPLY_EXAMPLES.map((r) => <button key={r} className="chip" onClick={() => setText(r)}>{r.length > 30 ? `${r.slice(0, 30)}…` : r}</button>)}
      </div>
      <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} />
      <label className="check small" style={{ margin: "8px 0 10px" }}>
        <input type="checkbox" checked={fault} onChange={(e) => setFault(e.target.checked)} />
        Break the calendar: it says “booked” but saves nothing
      </label>
      <div className="buttons">
        <button className="btn" onClick={() => run(api.reply(lead.id, text, fault ? ["calendar_drop"] : []))}>Send reply</button>
        <button className="btn ghost" onClick={() => run(api.checkReply(lead.id))}>Check inbox</button>
        <button className="btn ghost" onClick={() => run(api.followUp(lead.id))}>{lead.follow_ups >= 2 ? "Close as no response" : "Follow up now"}</button>
      </div>
      {lead.next_follow_up && <p className="small muted">
        {lead.follow_ups >= 2 ? "Closes as no response" : `Follow-up ${lead.follow_ups + 1} of 2 goes out`} on {shortDay(lead.next_follow_up)} if they don't reply. A reply stops it.
      </p>}
      {msg && <p className="small muted">{msg}</p>}
    </div>
  );
}

function Meeting({ meetings }) {
  if (!meetings.length) return null;
  return meetings.map((e) => {
    const d = new Date(e.start);
    return (
      <div key={e.id} className="meeting">
        <div className="cal">
          <small>{d.toLocaleDateString("en-GB", { month: "short", timeZone: TZ })}</small>
          <b>{d.toLocaleDateString("en-GB", { day: "numeric", timeZone: TZ })}</b>
        </div>
        <div>
          <b>{d.toLocaleDateString("en-GB", { weekday: "long", timeZone: TZ })}, {d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ })} UK</b>
          <div className="small muted">30-minute intro call · invite sent</div>
        </div>
      </div>
    );
  });
}

export default function LeadDetail({ id }) {
  const [lead, error] = usePolling(() => api.lead(id), [id], 1500);
  if (error) return <div className="card empty">{error}</div>;
  if (!lead) return <div className="card empty">Loading…</div>;
  const m = lead.memory || {};
  return (
    <>
      <a href="#/" className="back"><Icon name="back" size={15} /> All leads</a>
      <div className="card lead-head">
        <Avatar name={lead.name} large />
        <div>
          <h1>{lead.name}</h1>
          <div className="meta">{[lead.title, lead.company, lead.email].filter(Boolean).join(" · ")}</div>
        </div>
        <div className="right">
          <Band band={lead.fit_band} />
          <StatusBadge status={lead.status} />
        </div>
      </div>
      <Caught lead={lead} />
      <Decide lead={lead} caught={lead.claims.some((c) => !c.verified)} />
      <div className="layout">
        <div className="col">
          <div className="card card-pad">
            <div className="step-title"><span className="step-no">1</span><h3>What they asked</h3></div>
            <p className="quote">{lead.message}</p>
          </div>
          <div className="card card-pad">
            <div className="step-title"><span className="step-no">2</span><h3>Research and fit</h3></div>
            <Research research={m.research} />
          </div>
          <div className="card card-pad">
            <div className="step-title"><span className="step-no">3</span><h3>Emails</h3><span className="count small">{lead.emails.length}</span></div>
            <Emails lead={lead} />
          </div>
        </div>
        <div className="col">
          <div className="card card-pad">
            <h3><Icon name="shield" size={15} /> Checked results</h3>
            <Checks claims={lead.claims} />
          </div>
          {lead.meetings.length > 0 && (
            <div className="card card-pad">
              <h3><Icon name="calendar" size={15} /> Meeting</h3>
              <Meeting meetings={lead.meetings} />
            </div>
          )}
          <ReplyBox lead={lead} />
          <div className="card card-pad">
            <h3>CRM record</h3>
            {lead.crm ? (
              <>
                <dl className="kv">
                  <dt>Stage</dt><dd>{lead.crm.stage.replace(/_/g, " ")}</dd>
                  {lead.crm.fit_score != null && <><dt>Fit</dt><dd>{lead.crm.fit_score} / 100</dd></>}
                </dl>
                {lead.crm_notes.length > 0 && (
                  <ul className="notes">{lead.crm_notes.map((n, i) => <li key={i}><b>{n.author}:</b> {n.text}</li>)}</ul>
                )}
              </>
            ) : <p className="muted small">No CRM contact.</p>}
          </div>
        </div>
      </div>
      <div className="card card-pad" style={{ marginTop: 14 }}>
        <h3>Run trace <span className="count small">every model call, tool call, check and decision · click a row for input and output</span></h3>
        <Trace runs={lead.runs} />
      </div>
    </>
  );
}
