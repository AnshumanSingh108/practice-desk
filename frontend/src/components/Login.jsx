import React, { useState } from "react";
import { api } from "../api.js";

export default function Login({ onAuthed }) {
  const [mode, setMode] = useState("login");
  const [f, setF] = useState({ email: "", password: "", firm: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  async function submit(e) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      if (mode === "signup") await api.signup(f.email, f.password, f.firm);
      else await api.login(f.email, f.password);
      await onAuthed(await api.me());
    } catch (err) { setError(err.message); } finally { setBusy(false); }
  }

  return (
    <div className="center">
      <form className="card login" onSubmit={submit}>
        <h1>Practice Desk</h1>
        <p className="muted">Document intelligence for accounting practices</p>
        <label>Email<input type="email" value={f.email} onChange={set("email")} required autoFocus /></label>
        <label>Password<input type="password" value={f.password} onChange={set("password")} required minLength={8} /></label>
        {mode === "signup" && (
          <label>Firm name<input value={f.firm} onChange={set("firm")} required />
            <span className="muted small">Signing up creates a new firm that you own. To join an existing firm, ask its owner to add you.</span>
          </label>
        )}
        {error && <div className="banner err">{error}</div>}
        <button className="primary" disabled={busy}>{busy ? "…" : mode === "signup" ? "Create firm" : "Sign in"}</button>
        <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "signup" : "login"); setError(""); }}>
          {mode === "login" ? "New firm? Sign up" : "Have an account? Sign in"}
        </button>
      </form>
    </div>
  );
}
