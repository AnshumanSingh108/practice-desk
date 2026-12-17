import React, { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";

const LABEL = { queued: "Queued", processing: "Processing", ready: "Ready", failed: "Failed" };
const ACTIVE = new Set(["queued", "processing"]);

export default function Documents({ client, onOpen }) {
  const [docs, setDocs] = useState(null);
  const [results, setResults] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [drag, setDrag] = useState(false);
  const input = useRef();

  const load = useCallback(() => api.documents(client.id).then(setDocs, (e) => setError(e.message)), [client.id]);
  useEffect(() => { load(); }, [load]);
  // poll while anything is still being processed
  const active = docs?.some((d) => ACTIVE.has(d.status));
  useEffect(() => {
    if (!active) return;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [active, load]);

  async function send(files) {
    if (!files.length) return;
    setBusy(true); setError("");
    try {
      const r = await api.upload(client.id, files);
      setResults(r.results);
      await load();
    } catch (e) {
      if (e.results) setResults(e.results); else setError(e.message);
    } finally { setBusy(false); if (input.current) input.current.value = ""; }
  }

  async function retry(id) {
    try { await api.retry(id); await load(); } catch (e) { setError(e.message); }
  }

  return (
    <section>
      <div
        className={"drop" + (drag ? " over" : "")}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); send([...e.dataTransfer.files]); }}
      >
        <p>Drop PDF, PNG or JPEG files here (up to 50 per batch, 20 MB each)</p>
        <input ref={input} type="file" multiple accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg"
               onChange={(e) => send([...e.target.files])} disabled={busy} />
        {busy && <p className="muted">Uploading…</p>}
      </div>
      {error && <div className="banner err">{error}</div>}
      {results.length > 0 && (
        <ul className="results">
          {results.map((r, i) => (
            <li key={i} className={r.error ? "bad" : ""}>
              <strong>{r.filename}</strong>{" "}
              {r.duplicate ? "— already uploaded, using the existing copy" : r.error ? `— rejected: ${r.error.message}` : "— accepted, processing"}
            </li>
          ))}
        </ul>
      )}
      <table className="table">
        <thead><tr><th>File</th><th>Status</th><th>Pages</th><th>Uploaded</th><th /></tr></thead>
        <tbody>
          {docs === null && <tr><td colSpan="5" className="muted">Loading…</td></tr>}
          {docs?.length === 0 && <tr><td colSpan="5" className="muted">No documents yet.</td></tr>}
          {docs?.map((d) => (
            <tr key={d.id}>
              <td>{d.filename}</td>
              <td>
                <span className={`badge ${d.status}`}>{LABEL[d.status]}</span>
                {d.status === "failed" && <div className="small err-text">Failed at {d.failed_stage}: {d.error}</div>}
              </td>
              <td>{d.pages ?? "—"}</td>
              <td className="muted small">{new Date(d.created_at).toLocaleString()}</td>
              <td className="actions">
                {d.status === "ready" && <button className="link" onClick={() => onOpen(d.id)}>Open</button>}
                {d.status === "failed" && <button className="link" onClick={() => retry(d.id)}>Retry</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
