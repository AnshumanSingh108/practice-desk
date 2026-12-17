// Thin fetch wrapper. Auth is an httpOnly cookie set by the API, so nothing secret is ever held in JS.
const BASE = import.meta.env.VITE_API_URL || "";

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function request(path, { method = "GET", json, form } = {}) {
  const opts = { method, credentials: BASE ? "include" : "same-origin", headers: {} };
  if (json !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(json);
  }
  if (form) opts.body = form;
  const res = await fetch(`${BASE}/api${path}`, opts);
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const d = data?.detail;
    if (d && typeof d === "object" && !Array.isArray(d)) {
      const e = new ApiError(res.status, d.message || `Request failed (${res.status})`);
      e.results = d.results;  // all-rejected upload batch: per-file reasons
      throw e;
    }
    const msg = typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join("; ") : `Request failed (${res.status})`;
    throw new ApiError(res.status, msg);
  }
  return data;
}

export const api = {
  me: () => request("/auth/me"),
  login: (email, password) => request("/auth/login", { method: "POST", json: { email, password } }),
  signup: (email, password, firm_name) => request("/auth/signup", { method: "POST", json: { email, password, firm_name } }),
  logout: () => request("/auth/logout", { method: "POST" }),
  clients: (firmId) => request(`/firms/${firmId}/clients`),
  createClient: (firmId, name) => request(`/firms/${firmId}/clients`, { method: "POST", json: { name } }),
  documents: (clientId) => request(`/clients/${clientId}/documents`),
  document: (id) => request(`/documents/${id}`),
  retry: (id) => request(`/documents/${id}/retry`, { method: "POST" }),
  upload: (clientId, files) => {
    const form = new FormData();
    for (const f of files) form.append("files", f);
    return request(`/clients/${clientId}/documents`, { method: "POST", form });
  },
  extraction: (id) => request(`/documents/${id}/extraction`),
  pageImage: (id, page, width = 1000) => `${BASE}/api/documents/${id}/pages/${page}/image?width=${width}`,
  downloadUrl: (id) => `${BASE}/api/documents/${id}/extraction?download=true`,
  chat: (clientId, question, session_id, document_id) =>
    request(`/clients/${clientId}/chat`, { method: "POST", json: { question, session_id, document_id: document_id || null } }),
  sessions: (clientId) => request(`/clients/${clientId}/chat/sessions`),
  session: (clientId, sid) => request(`/clients/${clientId}/chat/sessions/${sid}`),
};
