// Passkeys (WebAuthn) in the browser. The server generates and verifies every ceremony with
// py_webauthn; this module only converts between JSON and the browser API.
import { post } from "./api.js";

const b64uToBuf = (s) => {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const bin = atob((s + pad).replaceAll("-", "+").replaceAll("_", "/"));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0)).buffer;
};
const bufToB64u = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)))
  .replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");

export const passkeysSupported = () => !!(window.PublicKeyCredential && navigator.credentials);

function creationOptions(o) {
  return { ...o, challenge: b64uToBuf(o.challenge), user: { ...o.user, id: b64uToBuf(o.user.id) },
    excludeCredentials: (o.excludeCredentials || []).map((c) => ({ ...c, id: b64uToBuf(c.id) })) };
}
function requestOptions(o) {
  return { ...o, challenge: b64uToBuf(o.challenge),
    allowCredentials: (o.allowCredentials || []).map((c) => ({ ...c, id: b64uToBuf(c.id) })) };
}
function serialize(cred) {
  const r = cred.response;
  const response = { clientDataJSON: bufToB64u(r.clientDataJSON) };
  if (r.attestationObject) {
    response.attestationObject = bufToB64u(r.attestationObject);
    response.transports = r.getTransports ? r.getTransports() : [];
  } else {
    response.authenticatorData = bufToB64u(r.authenticatorData);
    response.signature = bufToB64u(r.signature);
    response.userHandle = r.userHandle ? bufToB64u(r.userHandle) : null;
  }
  return { id: cred.id, rawId: bufToB64u(cred.rawId), type: cred.type, response };
}

export async function registerPasskey(name) {
  const o = await post("/api/auth/passkeys/register/options");
  const cred = await navigator.credentials.create({ publicKey: creationOptions(o.publicKey) });
  return post("/api/auth/passkeys/register/verify", { ceremony: o.ceremony, credential: serialize(cred), name });
}

export async function signInWithPasskey() {
  const o = await post("/api/auth/passkeys/login/options");
  const cred = await navigator.credentials.get({ publicKey: requestOptions(o.publicKey) });
  return post("/api/auth/passkeys/login/verify", { ceremony: o.ceremony, credential: serialize(cred) });
}

export async function stepUpWithPasskey() {
  const o = await post("/api/auth/step-up/passkey/options");
  const cred = await navigator.credentials.get({ publicKey: requestOptions(o.publicKey) });
  return post("/api/auth/step-up/passkey/verify", { ceremony: o.ceremony, credential: serialize(cred) });
}
