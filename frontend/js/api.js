const KEY = "qrsys.token";
export const BOOT_KEY = "qrsys.boot";   // last /auth/me + /meta of this token: the page draws before they return

export const session = {
  get token() { return localStorage.getItem(KEY); },
  set token(v) {
    if (v) localStorage.setItem(KEY, v);
    else { localStorage.removeItem(KEY); localStorage.removeItem(BOOT_KEY); }   // signing out forgets the cached profile
  },
  user: null,
  org: null,
  meta: null,
};

export class ApiError extends Error {
  constructor(status, body) {
    const invalid = Array.isArray(body?.detail); // FastAPI field validation (422): a list of problems
    super(body?.error || (invalid ? "validation" : body?.detail) || `HTTP ${status}`);
    this.status = status;
    this.code = body?.error || (invalid ? "validation" : typeof body?.detail === "string" ? body.detail : null);
    this.params = body?.params || {};
  }
}

export async function api(path, { method = "GET", body, raw = false } = {}) {
  const headers = {};
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(`/api${path}`, { method, headers, body: body !== undefined ? JSON.stringify(body) : undefined });
  if (res.status === 401 && !path.startsWith("/auth/login")) {
    session.token = null;
    location.hash = "#/login";
    throw new ApiError(401, { error: "unauthorized" });
  }
  if (res.status === 403 && session.user && !session.user.must_change_password) {
    const peek = await res.clone().json().catch(() => ({}));
    if (peek.detail === "password_change_required") { // an admin reset the password meanwhile
      session.user = null;
      window.dispatchEvent(new HashChangeEvent("hashchange"));
    }
  }
  if (raw) {
    if (!res.ok) throw new ApiError(res.status, await res.json().catch(() => ({})));
    return res;
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}

export async function download(path, filename) {
  const res = await api(path, { raw: true });
  const blob = await res.blob();
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

export async function upload(path, fields) {
  const fd = new FormData();
  for (const [k, v] of Object.entries(fields)) if (v !== undefined && v !== null && v !== "") fd.append(k, v);
  const res = await fetch(`/api${path}`, { method: "POST", headers: session.token ? { Authorization: `Bearer ${session.token}` } : {}, body: fd });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}
