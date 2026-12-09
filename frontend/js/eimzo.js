// Minimal client for the locally installed E-IMZO app (CAPIWS WebSocket protocol, as used by the official
// e-imzo.js / e-imzo-client.js). The key password is asked by E-IMZO in its own window; this page never sees it.
// Verify call names against the E-IMZO version deployed at the organization when integrating.

const URL_WS = (location.protocol === "https:" ? "wss://127.0.0.1:64443" : "ws://127.0.0.1:64646") + "/service/cryptapi";

function call(funcDef, timeoutMs = 120000) {
  return new Promise((resolve, reject) => {
    let ws;
    try { ws = new WebSocket(URL_WS); } catch (e) { reject(new Error("eimzo_not_running")); return; }
    const timer = setTimeout(() => { try { ws.close(); } catch { /* */ } reject(new Error("eimzo_timeout")); }, timeoutMs);
    ws.onerror = () => { clearTimeout(timer); reject(new Error("eimzo_not_running")); };
    ws.onopen = () => ws.send(JSON.stringify(funcDef));
    ws.onmessage = (ev) => {
      clearTimeout(timer);
      ws.close();
      let data;
      try { data = JSON.parse(ev.data); } catch { reject(new Error("eimzo_bad_reply")); return; }
      if (data.success === false) { const e = new Error(data.reason || "eimzo_failed"); e.reason = data.reason; reject(e); return; }
      resolve(data);
    };
  });
}

let keysSent = false;
async function ensureApiKeys(apiKeys) {
  if (keysSent || !apiKeys?.length) return;
  await call({ name: "apikey", arguments: apiKeys.flat() });
  keysSent = true;
}

// alias looks like "cn=ivanov ivan,name=ivan,surname=ivanov,o=...,uid=123456789,1.2.860.3.16.1.2=31205...,validfrom=...,validto=..."
function parseAlias(alias) {
  const out = {};
  for (const part of (alias || "").split(",")) {
    const i = part.indexOf("=");
    if (i > 0) out[part.slice(0, i).trim().toLowerCase()] = part.slice(i + 1).trim();
  }
  return {
    cn: (out.cn || "").toUpperCase(),
    org: out.o || "",
    tin: out.uid || out.tin || "",
    pinfl: out["1.2.860.3.16.1.2"] || out.pinfl || "",
    validTo: out.validto ? new Date(out.validto.replace(/\./g, "-")) : null,
  };
}

export async function listCertificates(apiKeys) {
  await ensureApiKeys(apiKeys);
  const res = await call({ plugin: "pfx", name: "list_all_certificates" });
  return (res.certificates || []).map((c) => ({ ...c, info: parseAlias(c.alias) }));
}

export async function signText(cert, text, apiKeys) {
  await ensureApiKeys(apiKeys);
  const key = await call({ plugin: "pfx", name: "load_key", arguments: [cert.disk, cert.path, cert.name, cert.alias] });
  const b64 = btoa(String.fromCharCode(...new TextEncoder().encode(text)));
  const res = await call({ plugin: "pkcs7", name: "create_pkcs7", arguments: [b64, key.keyId, "no"] });
  return res.pkcs7_64;
}
