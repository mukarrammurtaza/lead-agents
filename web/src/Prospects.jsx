import React, { useEffect, useState } from "react";
import { api } from "./api.js";
import { Icon, usePolling } from "./ui.jsx";

// Outbound: real businesses, every fact a quote from their own site, nothing sent until a person approves.
const STATUS = {
  found: "Found", researching: "Reading site", draft_ready: "Draft ready", needs_review: "Needs review",
  no_contact: "No published email", not_a_fit: "Not a fit", unreadable: "Site unreadable", sent: "Sent",
  skipped: "Skipped", suppressed: "Do not contact",
};
const TONE = { draft_ready: "ok", needs_review: "warn", sent: "ok", no_contact: "muted", not_a_fit: "muted",
  unreadable: "muted", skipped: "muted", suppressed: "bad", researching: "run", found: "run" };

const COUNTRY_ALIASES = { uae: "AE", emirates: "AE", uk: "GB", england: "GB", ksa: "SA" };

// Which Overture country a typed name means, and whether it's downloaded yet.
function OvertureCountry({ country }) {
  const [st] = usePolling(() => api.overtureStatus(), [], 5000);
  const [msg, setMsg] = useState(null);
  if (!st) return null;
  const typed = country.trim().toLowerCase();
  const code = COUNTRY_ALIASES[typed] || Object.keys(st).find((c) => c.toLowerCase() === typed || st[c].name.toLowerCase() === typed);
  if (!code) return <p className="small muted wide">Overture search covers {Object.values(st).map((c) => c.name).join(", ")}.</p>;
  const c = st[code];
  if (c.job === "downloading") return <p className="small muted wide">Downloading {c.name} from Overture Maps (about 2 minutes)…</p>;
  if (c.downloaded) return <p className="small muted wide">{c.name}: Overture data from {c.date}, searched locally.</p>;
  return (
    <p className="small wide">
      {c.job ? `Download failed (${c.job}). ` : `${c.name} isn't downloaded yet. `}
      <button type="button" className="btn ghost" onClick={() => api.overtureDownload(code).then(() => setMsg("Started.")).catch((e) => setMsg(e.message))}>
        Download {c.name} (once, about 2 minutes)
      </button> {msg}
    </p>
  );
}

function Find({ offers, onDone }) {
  const [offer, setOffer] = useState("consulting");
  const [mode, setMode] = useState("map");
  const [category, setCategory] = useState("");
  const [area, setArea] = useState("");
  const [country, setCountry] = useState("United Kingdom");
  const [sites, setSites] = useState("");
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);
  const o = offers.find((x) => x.key === offer);
  useEffect(() => { if (o && !o.categories.includes(category)) setCategory(o.categories[0]); }, [offer, offers]);
  const go = async (e) => {
    e.preventDefault();
    setBusy(true);
    setMsg("Searching…");
    try {
      const body = mode === "list" ? { offer, source: "list", country, websites: sites.split("\n").filter((l) => l.trim()) }
        : { offer, source: mode, category, area, country, limit: 10 };
      const r = await api.discover(body);
      setMsg(`Found ${r.found}, ${r.new} new. Each site is now being read; drafts appear below as they're ready.`);
      onDone();
    } catch (err) {
      setMsg(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="card card-pad find" onSubmit={go}>
      <h3>Find businesses</h3>
      <div className="fields">
        <label>Offer
          <select value={offer} onChange={(e) => { const f = e.target.value === "flowsense"; setOffer(e.target.value); setCountry(f ? "Qatar" : "United Kingdom"); setMode(f ? "overture" : "map"); }}>
            {offers.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
          </select>
        </label>
        <label>Source
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            <option value="map">OpenStreetMap (good for UK and US small businesses)</option>
            <option value="overture">Overture Maps (open data, best for the Gulf)</option>
            <option value="list">My list of websites</option>
          </select>
        </label>
        {mode !== "list" ? (
          <>
            <label>Kind of business
              <select value={category} onChange={(e) => setCategory(e.target.value)}>
                {(o?.categories || []).map((c) => <option key={c}>{c}</option>)}
              </select>
            </label>
            {mode === "map" && offer === "flowsense" && <p className="small muted wide">OpenStreetMap lists few Gulf companies with a website; Overture Maps finds far more.</p>}
            <label>{mode === "overture" ? "City (empty for the whole country)" : "City or region (as named on the map)"}
              <input value={area} onChange={(e) => setArea(e.target.value)} placeholder={offer === "flowsense" ? "Doha" : "Leeds"} required={mode === "map"} />
            </label>
          </>
        ) : (
          <label className="wide">Websites, one per line (optionally “Name | website”)
            <textarea rows={4} value={sites} onChange={(e) => setSites(e.target.value)} placeholder="Acme Contracting | acme.example" required />
          </label>
        )}
        <label>Country (the search stays inside it)
          <input value={country} onChange={(e) => setCountry(e.target.value)} placeholder={offer === "flowsense" ? "Qatar" : "United Kingdom"} required={mode !== "list"} />
        </label>
        {mode === "overture" && <OvertureCountry country={country} />}
      </div>
      <div className="buttons">
        <button className="btn" disabled={busy}>{busy ? "Searching…" : "Find and research"}</button>
        {msg && <span className="small muted">{msg}</span>}
      </div>
      <p className="small muted" style={{ marginTop: 10 }}>
        Only what their own website says is used, each fact with the exact words and the page. Emails are only ones
        they publish. Nothing is sent until you approve it.
      </p>
    </form>
  );
}

function Detail({ id, onChange }) {
  const [p, err] = usePolling(() => api.prospect(id), [id], 3000);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [msg, setMsg] = useState(null);
  useEffect(() => { if (p?.draft) { setSubject(p.draft.subject || ""); setBody(p.draft.body || ""); } }, [p?.id, p?.draft?.body]);
  if (err) return <div className="card empty"><p>This business isn't in the list any more ({err}).</p></div>;
  if (!p) return <div className="card card-pad">Loading…</div>;
  const canSend = ["draft_ready", "needs_review"].includes(p.status) && p.email;
  const act = (fn, done) => fn().then(() => { setMsg(done); onChange(); }).catch((e) => setMsg(e.message));
  return (
    <div className="card card-pad prospect">
      <div className="p-head">
        <div>
          <h2>{p.name}</h2>
          <div className="small muted">
            {p.category}{p.city && ` · ${p.city}`}{p.country && ` · ${p.country}`} ·{" "}
            <a href={p.website} target="_blank" rel="noreferrer">{p.domain}</a> ·{" "}
            <a href={p.source_url} target="_blank" rel="noreferrer">found on {{ openstreetmap: "OpenStreetMap", overture: "Overture Maps" }[p.source] || "your list"}</a>
          </div>
        </div>
        <span className={`pill ${TONE[p.status]}`}>{STATUS[p.status] || p.status}</span>
      </div>
      {p.status_reason && <p className="small">{p.status_reason}</p>}

      {p.score != null && (
        <>
          <div className="section-label">Fit {p.score}/100 ({p.band})</div>
          <ul className="breakdown">
            {p.breakdown.map((b) => <li key={b.criterion}><b>{b.points}/{b.max}</b> {b.criterion}: <span className="muted">{b.reason}</span></li>)}
          </ul>
        </>
      )}

      <div className="section-label">From their website ({p.facts.length} confirmed{p.dropped.length ? `, ${p.dropped.length} thrown out` : ""})</div>
      {p.facts.length ? (
        <ul className="facts">
          {p.facts.map((f, i) => (
            <li key={i}>
              <span className="muted">{f.fact}</span>
              <blockquote>“{f.quote}” <a href={f.url} target="_blank" rel="noreferrer">{new URL(f.url).pathname}</a></blockquote>
            </li>
          ))}
        </ul>
      ) : <p className="small muted">None yet.</p>}
      {p.dropped.length > 0 && (
        <details className="small">
          <summary>Thrown out: the model gave these, but the quote isn't on the page</summary>
          <ul>{p.dropped.map((d, i) => <li key={i} className="muted">{d.fact} — “{d.quote}” ({d.why})</li>)}</ul>
        </details>
      )}
      {p.email && <p className="small">Contact: <b>{p.email}</b>, published on <a href={p.email_url} target="_blank" rel="noreferrer">{p.email_url}</a></p>}

      {p.draft?.body && p.status !== "sent" && (
        <>
          {/united kingdom|^uk$|england|scotland|wales/i.test(p.country) && (
            <div className="alert warn"><p>UK rule (PECR): cold email is fine to limited companies, but sole traders and
              partnerships need consent first. Check the business on Companies House before sending.</p></div>
          )}
          <div className="section-label">Draft email {p.draft.problems?.length ? "(failed the fact check: edit before sending)" : "(passed the fact check)"}</div>
          {p.draft.problems?.length > 0 && <div className="alert warn"><p>{p.draft.problems.join("; ")}</p></div>}
          <input className="subject" value={subject} onChange={(e) => setSubject(e.target.value)} />
          <textarea rows={11} value={body} onChange={(e) => setBody(e.target.value)} />
        </>
      )}
      {p.status === "sent" && <p>Sent. <a href={`#/lead/${p.lead_id}`}>Open the lead</a>: follow-ups go out if they don't reply.</p>}
      <div className="buttons">
        {canSend && <button className="btn" onClick={() => act(() => api.approve(p.id, { subject, body }), "")}>Approve and send</button>}
        {!["sent", "suppressed"].includes(p.status) && <button className="btn ghost" onClick={() => act(() => api.skip(p.id), "Skipped.")}>Skip</button>}
        {!["sent", "suppressed"].includes(p.status) && <button className="btn ghost" onClick={() => act(() => api.skip(p.id, true), "Blocked.")}>Never contact</button>}
        {["unreadable", "no_contact", "needs_review"].includes(p.status) && <button className="btn ghost" onClick={() => act(() => api.research(p.id), "Reading again…")}>Read again</button>}
      </div>
      {msg && <p className="small muted">{msg}</p>}
    </div>
  );
}

export default function Prospects() {
  const [offers] = usePolling(api.outboundOffers, [], 60000);
  const [list, error] = usePolling(api.prospects, [], 3000);
  const [sel, setSel] = useState(null);
  const [tick, setTick] = useState(0);
  if (error) return <div className="card empty">Can't reach the API: {error}</div>;
  const rows = list || [];
  const ready = rows.filter((p) => ["draft_ready", "needs_review"].includes(p.status)).length;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Find clients</h1>
          <p>Real businesses, researched from their own websites. You approve every email before it goes out.</p>
        </div>
      </div>
      {offers && <Find offers={offers} onDone={() => setTick(tick + 1)} />}
      <div className="prospects-grid">
        <div className="card table-card">
          <div className="table-toolbar"><b>Businesses <span className="muted">{rows.length}</span></b><span className="small muted">{ready} drafts to review</span></div>
          {!rows.length ? <div className="empty"><p>None yet. Search above.</p></div> : (
            <table className="leads">
              <thead><tr><th>Business</th><th>Fit</th><th>Status</th></tr></thead>
              <tbody>
                {rows.map((p) => (
                  <tr key={p.id} onClick={() => setSel(p.id)} className={sel === p.id ? "on" : ""}>
                    <td><div className="name">{p.name}</div><div className="sub">{p.domain} · {p.offer === "flowsense" ? "Flowsense" : "AI consulting"}</div></td>
                    <td>{p.score != null ? <b>{p.score}</b> : "–"}<div className="sub">{p.facts_count} facts</div></td>
                    <td><span className={`pill ${TONE[p.status]}`}>{STATUS[p.status] || p.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        {sel ? <Detail id={sel} key={sel} onChange={() => setTick(tick + 1)} /> : (
          <div className="card empty"><Icon name="users" size={20} /><p>Pick a business to see what was found and the draft.</p></div>
        )}
      </div>
    </>
  );
}
