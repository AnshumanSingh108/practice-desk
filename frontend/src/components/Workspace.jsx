import React, { useState } from "react";
import Documents from "./Documents.jsx";
import Chat from "./Chat.jsx";
import Viewer from "./Viewer.jsx";

/** One client workspace. `focus` = {documentId, page, bbox} opens the viewer on a cited place. */
export default function Workspace({ client }) {
  const [tab, setTab] = useState("documents");
  const [focus, setFocus] = useState(null);

  const open = (documentId, page = 1, bbox = null) => { setFocus({ documentId, page, bbox }); setTab("viewer"); };

  return (
    <>
      <h2>{client.name}</h2>
      <div className="tabs">
        {[["documents", "Documents"], ["ask", "Ask"], ...(focus ? [["viewer", "Viewer"]] : [])].map(([k, label]) => (
          <button key={k} className={"tab" + (tab === k ? " active" : "")} onClick={() => setTab(k)}>{label}</button>
        ))}
      </div>
      {/* keep Documents and Chat mounted so polling / conversation survive tab switches */}
      <div hidden={tab !== "documents"}><Documents client={client} onOpen={open} /></div>
      <div hidden={tab !== "ask"}><Chat client={client} onOpen={open} /></div>
      {tab === "viewer" && focus && <Viewer key={focus.documentId} focus={focus} onFocus={setFocus} />}
    </>
  );
}
