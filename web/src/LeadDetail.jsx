import React, { useState } from "react";
import { api } from "./api.js";
import { Band, Pill, STATUS_LABEL, usePolling } from "./ui.jsx";

const fmtMs = (ms) => (ms == null ? "" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

function Claims({ claims }) {
  if (!claims.length) return <p className="muted">No claims yet.</p>;
  return (
    <ul className="claims">
      {claims.map((c) => (
        <li key={c.id} className={c.verified ? "ok" : "bad"}>
          <span className="mark">{c.verified ? "✓" : "✕"}</span>
          <div>
            <b>{c.agent}</b> says <code>{c.kind}</code>
            <div className={c.verified ? "muted" : "evidence-bad"}>{c.evidence}</div>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Research({ research }) {
  if (!research) return <p className="muted">Not researched yet.</p>;
  const c = research.company;
  const read = research.read || {};
  return (
    <div className="research">
      {c ? (
        <p>
          <b>{c.name}</b> · {c.industry.replace("_", " ")} · {c.employees} employees · {c.country}
          <br />
          <span className="muted">{c.description} (matched by {c.matched_by?.replace("_", " ")})</span>
        </p>
      ) : (
        <p className="muted">Company not found in the lookup.</p>
      )}
      {read.category && (
        <p>
          Read as <b>{read.category.replace("_", " ")}</b>, need <b>{read.need}</b>, timeline <b>{read.timeline?.replace("_", " ")}</b>
          {read.need_summary && <> · “{read.need_summary}”</>}
        </p>
      )}
      {research.breakdown?.length > 0 && (
        <table className="breakdown">
          <tbody>
            {research.breakdown.map((p, i) => (
              <tr key={i}>
                <td>{p.criterion}</td>
                <td className="num">{p.points}</td>
                <td className="muted">{p.reason}</td>
              </tr>
            ))}
            <tr className="total">
              <td>fit</td>
              <td className="num">{research.score}</td>
              <td><Band band={research.band} /></td>
            </tr>
          </tbody>
        </table>
      )}
      <p className="muted">{research.reason}</p>
    </div>
  );
}

function Step({ s }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <tr className={`step ${s.ok ? "" : "step-bad"}`} onClick={() => setOpen(!open)}>
        <td className="num muted">{s.seq}</td>
        <td>{s.agent}</td>
        <td><span className={`kind kind-${s.kind}`}>{s.kind}</span></td>
        <td>{s.name}</td>
        <td className="num">{fmtMs(s.duration_ms)}</td>
        <td className="num muted">{s.tokens_in + s.tokens_out || ""}</td>
        <td>{s.ok ? "" : "✕"}</td>
      </tr>
      {open && (
        <tr className="step-detail">
          <td colSpan={7}>
            <div className="io">
              <div><h4>Input</h4><pre>{JSON.stringify(s.input, null, 2)}</pre></div>
              <div><h4>Output</h4><pre>{JSON.stringify(s.output, null, 2)}</pre></div>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function Trace({ runs }) {
  if (!runs.length) return <p className="muted">No runs yet.</p>;
  return runs.map((r) => (
    <div key={r.id} className="run">
      <div className="run-head">
        Run {r.id} · <b>{r.trigger}</b> · {r.status} · {fmtMs(r.duration_ms)} · {r.tokens_in + r.tokens_out} tokens
        {r.error && <span className="error"> · {r.error}</span>}
      </div>
      <table className="trace">
        <thead>
          <tr><th>#</th><th>Agent</th><th>Kind</th><th>Step</th><th>Time</th><th>Tokens</th><th></th></tr>
        </thead>
        <tbody>{r.steps.map((s) => <Step key={s.seq} s={s} />)}</tbody>
      </table>
    </div>
  ));
}

const REPLY_EXAMPLES = [
  "Option 2 works for me, thanks.",
  "None of those work, could we do Friday afternoon instead?",
  "Could we do Thursday at 2pm?",
  "Thanks, but we've decided not to go ahead.",
  "I am out of the office until next week with limited access to email.",
];

function Actions({ lead }) {
  const [text, setText] = useState(REPLY_EXAMPLES[0]);
  const [fault, setFault] = useState(false);
  const [msg, setMsg] = useState(null);
  const run = (p) => p.then(() => setMsg("Started. The page updates as the agents work.")).catch((e) => setMsg(e.message));

  if (lead.status === "needs_human")
    return (
      <div className="card action">
        <h3>A human needs to decide</h3>
        <p>{lead.status_reason}</p>
        <div className="buttons">
          {["hot", "warm", "cold"].map((b) => (
            <button key={b} onClick={() => run(api.decide(lead.id, { outcome: "scored", band: b }))}>Treat as {b}</button>
          ))}
          <button className="secondary" onClick={() => run(api.decide(lead.id, { outcome: "disqualified" }))}>Disqualify</button>
        </div>
        {msg && <p className="muted">{msg}</p>}
      </div>
    );
  if (lead.status === "awaiting_reply")
    return (
      <div className="card action">
        <h3>Simulate the lead's reply</h3>
        <p className="muted">Sent from the lead's address to the sales inbox through Mailpit; the booking agent reads it there.</p>
        <div className="chips">
          {REPLY_EXAMPLES.map((r) => <button key={r} className="chip" onClick={() => setText(r)}>{r.slice(0, 34)}…</button>)}
        </div>
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={3} />
        <label className="check">
          <input type="checkbox" checked={fault} onChange={(e) => setFault(e.target.checked)} /> Simulate a calendar that
          says “booked” but saves nothing
        </label>
        <div className="buttons">
          <button onClick={() => run(api.reply(lead.id, text, fault ? ["calendar_drop"] : []))}>Send reply</button>
          <button className="secondary" onClick={() => run(api.checkReply(lead.id))}>Check inbox for a real reply</button>
        </div>
        {msg && <p className="muted">{msg}</p>}
      </div>
    );
  return null;
}

export default function LeadDetail({ id }) {
  const [lead, error] = usePolling(() => api.lead(id), [id], 1500);
  if (error) return <p className="error">{error}</p>;
  if (!lead) return <p className="muted">Loading…</p>;
  const m = lead.memory || {};
  return (
    <div className="detail">
      <a href="#/" className="back">← All leads</a>
      <div className="detail-head">
        <div>
          <h2>{lead.name}</h2>
          <div className="muted">{[lead.title, lead.company, lead.email].filter(Boolean).join(" · ")}</div>
        </div>
        <div className="right">
          <Band band={lead.fit_band} score={lead.fit_score} />
          <Pill kind={lead.status}>{STATUS_LABEL[lead.status] || lead.status}</Pill>
        </div>
      </div>
      {lead.status_reason && <p className="reason-line">{lead.status_reason}</p>}
      <Actions lead={lead} />
      <div className="grid">
        <div className="card">
          <h3>Their message</h3>
          <p className="message">{lead.message}</p>
        </div>
        <div className="card">
          <h3>Checked results</h3>
          <Claims claims={lead.claims} />
        </div>
        <div className="card">
          <h3>Research and fit</h3>
          <Research research={m.research} />
        </div>
        <div className="card">
          <h3>CRM</h3>
          {lead.crm ? (
            <>
              <p>Stage <code>{lead.crm.stage}</code>{lead.crm.fit_score != null && <> · fit {lead.crm.fit_score}</>}</p>
              <ul className="notes">
                {lead.crm_notes.map((n, i) => <li key={i}><b>{n.author}</b> {n.text}</li>)}
              </ul>
            </>
          ) : <p className="muted">No CRM contact.</p>}
          {lead.meetings.length > 0 && (
            <>
              <h3>Meetings</h3>
              {lead.meetings.map((e) => (
                <p key={e.id}>📅 {new Date(e.start).toLocaleString("en-GB", { dateStyle: "full", timeStyle: "short", timeZone: "Europe/London" })}</p>
              ))}
            </>
          )}
        </div>
      </div>
      <div className="card">
        <h3>Emails (from Mailpit)</h3>
        {lead.emails_error && <p className="error">Mailpit: {lead.emails_error}</p>}
        {!lead.emails.length && <p className="muted">None.</p>}
        {lead.emails.map((e) => (
          <div key={e.id} className={`email ${e.from === lead.email ? "inbound" : "outbound"}`}>
            <div className="muted">{e.from} · {e.subject}</div>
            <pre>{e.text}</pre>
          </div>
        ))}
        {m.followup?.draft && (
          <div className="email held">
            <div className="muted">Held draft (failed the fact check, not sent)</div>
            <pre>{m.followup.draft}</pre>
          </div>
        )}
      </div>
      <div className="card">
        <h3>Run trace</h3>
        <p className="muted">Every model call, tool call, check and decision. Click a row for its input and output.</p>
        <Trace runs={lead.runs} />
      </div>
    </div>
  );
}
