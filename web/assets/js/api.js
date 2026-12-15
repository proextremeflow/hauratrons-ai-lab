// HTTP client for the Hauratrons AI Lab API. Same-origin only; the session
// cookie is HttpOnly, the CSRF token is kept in memory for unsafe requests.

let csrfToken = "";
export const setCsrf = (t) => { csrfToken = t || ""; };

export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

let onUnauthorized = () => {};
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn; };

// Sensitive actions answer 403 with "X-HAL-Step-Up: required". The handler asks the user to
// confirm with a passkey or a fresh authenticator code; the request is then retried once.
let onStepUp = async () => false;
export const setStepUpHandler = (fn) => { onStepUp = fn; };

export async function api(path, { method = "GET", body, raw = false, retried = false } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken;
  let res;
  try {
    res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError(0, "The server cannot be reached. Check your connection.");
  }
  if (raw) return res;
  let data = null;
  const text = await res.text();
  if (text) { try { data = JSON.parse(text); } catch { data = { detail: text.slice(0, 300) }; } }
  if (!res.ok) {
    if (res.status === 403 && res.headers.get("X-HAL-Step-Up") === "required" && !retried) {
      if (await onStepUp()) return api(path, { method, body, raw, retried: true });
    }
    if (res.status === 401 && !path.startsWith("/api/auth/login")) onUnauthorized();
    throw new ApiError(res.status, (data && data.detail) || `Request failed (${res.status}).`);
  }
  return data;
}

export const get = (p) => api(p);
export const post = (p, body = {}) => api(p, { method: "POST", body });
export const put = (p, body = {}) => api(p, { method: "PUT", body });
export const del = (p) => api(p, { method: "DELETE" });
