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
      if (data.success === false) {
        const e = new Error(data.reason || "eimzo_failed");
        e.reason = data.reason; e.status = data.status;
        if (noKey(e)) e.message = "eimzo_no_apikey";
        reject(e); return;
      }
      resolve(data);
    };
  });
}

// E-IMZO answers only pages whose domain has an API key (issued by E-IMZO for that domain). The keys for
// localhost and 127.0.0.1 are public (the official e-imzo-client.js carries them), so a local run works as is;
// the site's own domain gets its key from the server (EIMZO_API_KEYS).
const DEFAULT_KEYS = [
  ["localhost", "96D0C1491615C82B9A54D9989779DF825B690748224C2B04F500F370D51827CE2644D8D4A82C18184D73AB8530BB8ED537269603F61DB0D03D2104ABF789970B"],
  ["127.0.0.1", "A7BCFA5D490B351BE0754130DF03A068F855DB4333D43921125B9CF2670EF6A40370C646B90401955E1F7BC9CDBF59CE0B2C5467D820BE189C845D0B79CFC96F"],
];
let keysSent = false;
async function ensureApiKeys(apiKeys) {
  if (keysSent) return;
  await call({ name: "apikey", arguments: [...DEFAULT_KEYS, ...(apiKeys || [])].flat() });
  keysSent = true;
}
// "API-key для домена … недействителен" (status -1022): the site's domain has no E-IMZO key
const noKey = (e) => e?.reason && (/api-?key/i.test(e.reason) || String(e.status) === "-1022");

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

// Everything the "My E-IMZO keys" window shows: is E-IMZO running, which version, does this site's domain have
// its key, and the keys (certificates) found on this computer and its flash drives.
export async function status(apiKeys) {
  const out = { running: false, version: null, apikey: null, certs: [], error: null };
  try {
    const v = await call({ name: "version" }, 8000);
    out.running = true;
    out.version = [v.major, v.minor, v.patch].filter(Boolean).join(".");
  } catch (e) { out.error = e.message; return out; }
  try {
    out.certs = await listCertificates(apiKeys);
    out.apikey = true;
  } catch (e) { out.apikey = e.message === "eimzo_no_apikey" ? false : null; out.error = e.message; }
  return out;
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
