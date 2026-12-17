import React, { useCallback, useEffect, useState } from "react";
import { api } from "./api.js";
import Login from "./components/Login.jsx";
import Workspace from "./components/Workspace.jsx";

const ADMIN = ["owner", "admin"];

export default function App() {
  const [user, setUser] = useState(undefined); // undefined = still checking, null = signed out
  const [clients, setClients] = useState([]);
  const [clientId, setClientId] = useState(null);
  const [error, setError] = useState("");

  const firm = user?.firms?.[0];
  const isAdmin = firm && ADMIN.includes(firm.role);

  const loadClients = useCallback(async (u) => {
    const f = u?.firms?.[0];
    if (!f) return;
    const list = await api.clients(f.firm_id);
    setClients(list);
    setClientId((cur) => (list.some((c) => c.id === cur) ? cur : list[0]?.id ?? null));
  }, []);

  useEffect(() => {
    api.me().then(
      (u) => { setUser(u); loadClients(u).catch((e) => setError(e.message)); },
      () => setUser(null),
    );
  }, [loadClients]);

  async function onAuthed(u) {
    setUser(u);
    await loadClients(u);
  }

  async function logout() {
    await api.logout().catch(() => {});
    setUser(null); setClients([]); setClientId(null);
  }

  async function addClient() {
    const name = window.prompt("Client workspace name");
    if (!name?.trim()) return;
    try {
      const c = await api.createClient(firm.firm_id, name.trim());
      await loadClients(user);
      setClientId(c.id);
    } catch (e) { setError(e.message); }
  }

  if (user === undefined) return <div className="center muted">Loading…</div>;
  if (!user) return <Login onAuthed={onAuthed} />;

  const client = clients.find((c) => c.id === clientId);
  return (
    <div className="shell">
      <header className="top">
        <strong>Practice Desk</strong>
        <span className="muted">{firm?.firm_name} · {firm?.role}</span>
        <span className="spacer" />
        <span className="muted">{user.email}</span>
        <button className="ghost" onClick={logout}>Sign out</button>
      </header>
      <div className="body">
        <nav className="side">
          <div className="side-h">Clients {isAdmin && <button className="link" onClick={addClient}>+ New</button>}</div>
          {clients.length === 0 && <p className="muted small">No client workspaces assigned to you yet.</p>}
          {clients.map((c) => (
            <button key={c.id} className={"nav-item" + (c.id === clientId ? " active" : "")} onClick={() => setClientId(c.id)}>
              {c.name}
            </button>
          ))}
        </nav>
        <main className="main">
          {error && <div className="banner err" onClick={() => setError("")}>{error}</div>}
          {client ? <Workspace key={client.id} client={client} /> : <p className="muted">Select a client.</p>}
        </main>
      </div>
    </div>
  );
}
