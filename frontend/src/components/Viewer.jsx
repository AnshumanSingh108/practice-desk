import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";

/** A value with its citation. Clicking jumps the page view to the cited box. */
function Field({ label, cited, onGo }) {
  if (!cited) return null;
  const s = cited.source;
  return (
    <tr className={cited.needs_review ? "review" : ""}>
      <th>{label}</th>
      <td>
        {cited.value ?? <em className="muted">not present</em>}
        {cited.raw && cited.raw !== cited.value && <span className="muted small"> (page shows “{cited.raw}”)</span>}
        {cited.needs_review && <span className="tag warn">needs review</span>}
        {cited.suggested && <div className="small muted">suggested: {cited.suggested} (not applied)</div>}
      </td>
      <td>{s && <button className="link" onClick={() => onGo(s.page, s.bbox)}>p.{s.page}</button>}</td>
    </tr>
  );
}

export default function Viewer({ focus, onFocus }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [text, setText] = useState(false);
  const { documentId, page, bbox } = focus;
  const go = (p, b = null) => onFocus({ documentId, page: p, bbox: b });

  useEffect(() => { api.extraction(documentId).then(setData, (e) => setError(e.message)); }, [documentId]);
  const pageData = useMemo(() => data?.pages?.find((p) => p.page_no === page), [data, page]);

  if (error) return <div className="banner err">{error}</div>;
  if (!data) return <p className="muted">Loading…</p>;
  const inv = data.invoice;
  const reg = data.registration;
  const parties = inv ? Object.entries(inv.parties) : reg ? [["registrant", reg]] : [];

  return (
    <div className="viewer">
      <div className="panel">
        <div className="row">
          <strong>{data.doc_type.replace("_", " ")}</strong>
          <span className="muted small">{data.page_count} page{data.page_count > 1 ? "s" : ""}</span>
          <span className="spacer" />
          <a className="link" href={api.downloadUrl(documentId)}>Download JSON</a>
        </div>

        {data.warnings.length > 0 && (
          <div className="warnings">
            <h4>Checks</h4>
            {data.warnings.map((w, i) => (
              <div key={i} className={"warn-item " + w.severity}>
                <strong>{w.code.replaceAll("_", " ")}</strong>: {w.message}
                {w.source && <button className="link" onClick={() => go(w.source.page, w.source.bbox)}>p.{w.source.page}</button>}
              </div>
            ))}
          </div>
        )}
        {data.flags.length > 0 && (
          <div className="warnings">
            <h4>Needs a human look</h4>
            {data.flags.map((f, i) => (
              <div key={i} className="warn-item">
                <strong>{f.kind.replaceAll("_", " ")}</strong>: {f.note}
                {f.text && <span className="muted"> — unverified reading “{f.text}”</span>}
                <button className="link" onClick={() => go(f.page, f.bbox)}>p.{f.page}</button>
              </div>
            ))}
          </div>
        )}

        {inv && (
          <table className="kv"><tbody>
            <Field label="Vendor" cited={inv.vendor} onGo={go} />
            <Field label="Number" cited={inv.invoice_number} onGo={go} />
            <Field label="Date" cited={inv.date} onGo={go} />
            <Field label="Total" cited={inv.displayed_total} onGo={go} />
            {inv.references.map((r, i) => <Field key={i} label={r.label} cited={r.value} onGo={go} />)}
          </tbody></table>
        )}
        {parties.map(([role, p]) => (
          <table className="kv" key={role}><tbody>
            <Field label={role.replace("_", " ")} cited={p.name} onGo={go} />
            <Field label="GSTIN" cited={p.gstin} onGo={go} />
            {p.gstin_format_valid === false && <tr><th /><td className="err-text small">GSTIN format is not valid</td><td /></tr>}
            {Object.entries(p.fields || {}).map(([k, c]) => <Field key={k} label={k} cited={c} onGo={go} />)}
          </tbody></table>
        ))}
        {data.key_values.length > 0 && (
          <table className="kv"><tbody>
            {data.key_values.map((k, i) => <Field key={i} label={k.label} cited={k.value} onGo={go} />)}
          </tbody></table>
        )}

        {inv?.line_items.length > 0 && (
          <>
            <h4>Line items ({inv.line_items.length})</h4>
            <div className="scroll">
              <table className="table compact">
                <thead><tr><th>#</th><th>Description</th><th>Qty</th><th>Rate</th><th>Amount</th><th>p.</th></tr></thead>
                <tbody>
                  {inv.line_items.map((li, i) => (
                    <tr key={i} className={li.needs_review ? "review" : ""} onClick={() => go(li.source.page, li.source.bbox)}>
                      <td>{li.row_index + 1}</td>
                      <td>{li.description?.value}</td>
                      <td>{li.quantity?.value ?? "—"} {li.uom?.value}</td>
                      <td>{li.unit_price?.value ?? "—"}</td>
                      <td>{li.amount?.value ?? "—"}</td>
                      <td>{li.source.page}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {inv.summary_lines.length > 0 && (
              <table className="kv"><tbody>
                {inv.summary_lines.map((s, i) => <Field key={i} label={s.label} cited={s.amount} onGo={go} />)}
              </tbody></table>
            )}
          </>
        )}
      </div>

      <div className="pageview">
        <div className="row">
          <button className="ghost" disabled={page <= 1} onClick={() => go(page - 1)}>‹ Prev</button>
          <span>Page {page} / {data.page_count}</span>
          <button className="ghost" disabled={page >= data.page_count} onClick={() => go(page + 1)}>Next ›</button>
          <span className="spacer" />
          {pageData && <span className="muted small">{pageData.method === "ocr" ? "read by OCR" : "text layer"}</span>}
          <label className="small"><input type="checkbox" checked={text} onChange={(e) => setText(e.target.checked)} /> Transcript</label>
        </div>
        {text ? (
          <pre className="transcript">{pageData?.text || "(no text on this page)"}</pre>
        ) : (
          <div className="imgwrap">
            <img src={api.pageImage(documentId, page)} alt={`Page ${page}`} />
            {bbox && (
              <div className="hl" style={{
                left: `${bbox[0] * 100}%`, top: `${bbox[1] * 100}%`,
                width: `${(bbox[2] - bbox[0]) * 100}%`, height: `${(bbox[3] - bbox[1]) * 100}%`,
              }} />
            )}
          </div>
        )}
      </div>
    </div>
  );
}
