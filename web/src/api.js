async function call(method, path, body) {
  const res = await fetch(path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error(detail || `${res.status} ${res.statusText}`);
  }
  return data;
}

export const api = {
  leads: () => call("GET", "/api/leads"),
  lead: (id) => call("GET", `/api/leads/${id}`),
  createLead: (body) => call("POST", "/api/leads", body),
  reply: (id, text, faults = []) => call("POST", `/api/leads/${id}/reply`, { text, faults }),
  checkReply: (id) => call("POST", `/api/leads/${id}/check-reply`),
  followUp: (id) => call("POST", `/api/leads/${id}/follow-up`),
  decide: (id, body) => call("POST", `/api/leads/${id}/decision`, body),
  calendar: () => call("GET", "/api/calendar?days=21"),
  stats: () => call("GET", "/api/stats"),
  evalResults: () => call("GET", "/api/eval"),
  outboundOffers: () => call("GET", "/api/outbound/offers"),
  discover: (body) => call("POST", "/api/outbound/discover", body),
  overtureStatus: () => call("GET", "/api/outbound/overture"),
  overtureDownload: (country) => call("POST", `/api/outbound/overture/${encodeURIComponent(country)}/download`),
  prospects: () => call("GET", "/api/outbound/prospects"),
  prospect: (id) => call("GET", `/api/outbound/prospects/${id}`),
  research: (id) => call("POST", `/api/outbound/prospects/${id}/research`),
  approve: (id, body) => call("POST", `/api/outbound/prospects/${id}/approve`, body),
  skip: (id, block = false) => call("POST", `/api/outbound/prospects/${id}/skip?block=${block}`),
};
