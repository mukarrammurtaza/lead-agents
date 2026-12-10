import React, { useState } from "react";
import { api } from "./api.js";

const EXAMPLES = {
  "Good fit": {
    name: "Priya Raman", email: "priya.raman@harbourline.example", company: "Harbourline Freight", title: "Head of Operations",
    message: "We process around 400 customs documents a week by hand and re-key them into our TMS. We'd like to automate document intake. Hoping to start in the next few weeks.",
  },
  "Unknown company": {
    name: "Olivia Grant", email: "olivia@zephyranalytics.example", company: "Zephyr Analytics", title: "COO",
    message: "We're looking to automate our month-end reporting. Can we set up a call?",
  },
  "Vendor pitch": {
    name: "Kevin Shaw", email: "kevin@junipersoftware.example", company: "Juniper Software Studio", title: "Business Development",
    message: "We help agencies like yours get 50 qualified leads per month. Can I send you our pricing?",
  },
  "Not what we do": {
    name: "Paul Dawson", email: "paul@quaysidecouriers.example", company: "Quayside Couriers", title: "Owner",
    message: "Do you build websites? We need a new one with online booking.",
  },
};

const EMPTY = { name: "", email: "", company: "", title: "", message: "" };

export default function NewLead() {
  const [form, setForm] = useState(EMPTY);
  const [fault, setFault] = useState(false);
  const [error, setError] = useState(null);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  const submit = async (e) => {
    e.preventDefault();
    setError(null);
    try {
      const lead = await api.createLead({ ...form, faults: fault ? ["email_drop"] : [] });
      window.location.hash = `#/lead/${lead.id}`;
    } catch (err) {
      setError(err.message);
    }
  };
  return (
    <form className="card new-lead" onSubmit={submit}>
      <div>
        <h2>New lead</h2>
        <p className="muted" style={{ margin: "4px 0 0" }}>
        What a website contact form would send. Companies come from a fictional directory (see <code>data/companies.json</code>);
        all email goes to Mailpit.
        </p>
      </div>
      <div className="chips">
        {Object.entries(EXAMPLES).map(([k, v]) => (
          <button type="button" key={k} className="chip" onClick={() => setForm({ ...v, email: v.email.replace("@", `+${Date.now() % 10000}@`) })}>
            {k}
          </button>
        ))}
      </div>
      <div className="fields">
        <label>Name<input value={form.name} onChange={set("name")} required /></label>
        <label>Email<input type="email" value={form.email} onChange={set("email")} required /></label>
        <label>Company<input value={form.company} onChange={set("company")} /></label>
        <label>Job title<input value={form.title} onChange={set("title")} /></label>
      </div>
      <label>Message<textarea rows={4} value={form.message} onChange={set("message")} /></label>
      <label className="check">
        <input type="checkbox" checked={fault} onChange={(e) => setFault(e.target.checked)} />
        Simulate an email integration that says “sent” but sends nothing (watch the check catch it)
      </label>
      {error && <p className="error">{error}</p>}
      <div><button className="btn" type="submit">Submit lead</button></div>
    </form>
  );
}
