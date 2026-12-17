import React, { useEffect, useRef, useState } from "react";
import { api } from "../api.js";

const SAMPLES = [
  "What is the deadline to file a remedy request for a delayed cold-chain shipment?",
  "What is the total on the invoice?",
  "Which GSTIN is on the registration?",
];

function Citations({ items, onOpen }) {
  if (!items?.length) return null;
  return (
    <ol className="cites">
      {items.map((c, i) => (
        <li key={i}>
          <button className="link" onClick={() => onOpen(c.document_id, c.page, c.bbox)}>
            {c.filename} · p.{c.page}{c.page_end > c.page ? `–${c.page_end}` : ""}{c.clause_ref ? ` · §${c.clause_ref}` : ""}
          </button>
          <div className="quote">“{c.quote}”</div>
        </li>
      ))}
    </ol>
  );
}

export default function Chat({ client, onOpen }) {
  const [messages, setMessages] = useState([]); // {role, content, result?}
  const [sid, setSid] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const end = useRef();

  const loadSessions = () => api.sessions(client.id).then(setSessions, () => {});
  useEffect(() => { loadSessions(); }, [client.id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, busy]);

  async function ask(text) {
    const question = text.trim();
    if (question.length < 2 || busy) return;
    setQ(""); setError(""); setBusy(true);
    setMessages((m) => [...m, { role: "user", content: question }]);
    try {
      const r = await api.chat(client.id, question, sid);
      setSid(r.session_id);
      setMessages((m) => [...m, { role: "assistant", content: r.answer, result: r }]);
      loadSessions();
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  }

  async function openSession(id) {
    const s = await api.session(client.id, id);
    setSid(id);
    setMessages(s.messages.map((m) => ({ role: m.role, content: m.content, result: m.result })));
  }

  return (
    <section className="chat">
      <aside className="sessions">
        <button className="link" onClick={() => { setSid(null); setMessages([]); }}>+ New chat</button>
        {sessions.map((s) => (
          <button key={s.id} className={"nav-item small" + (s.id === sid ? " active" : "")} onClick={() => openSession(s.id)}>
            {s.title || "Chat"}
          </button>
        ))}
      </aside>
      <div className="thread">
        <div className="msgs">
          {messages.length === 0 && (
            <div className="muted">
              <p>Ask about {client.name}’s documents. Answers are copied from the documents and cite the page; if the documents don’t say, you’ll get “Not found”.</p>
              {SAMPLES.map((s) => <button key={s} className="chip" onClick={() => ask(s)}>{s}</button>)}
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} className={`msg ${m.role}`}>
              {m.role === "assistant" && m.result && !m.result.found ? (
                <div className="notfound"><strong>Not found.</strong> {m.content.replace(/^Not found\.?\s*/, "")}</div>
              ) : (
                <div>{m.content}</div>
              )}
              {m.result?.found && <Citations items={m.result.citations} onOpen={onOpen} />}
              {m.result?.cached && <span className="tag">cached</span>}
            </div>
          ))}
          {busy && <div className="msg assistant muted">Searching the documents…</div>}
          <div ref={end} />
        </div>
        {error && <div className="banner err">{error}</div>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(q); }}>
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask a question about this client's documents" maxLength={1000} />
          <button className="primary" disabled={busy || q.trim().length < 2}>Ask</button>
        </form>
      </div>
    </section>
  );
}
