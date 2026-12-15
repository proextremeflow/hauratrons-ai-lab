// Voice dictation for product directives (Web Speech API).
//
// Privacy: by default the browser may send microphone audio to a cloud speech
// service (in Chrome, Google's). This control therefore asks for on-device
// recognition (processLocally = true) unless the owner explicitly allows the
// cloud service. The choice is kept in localStorage on this device only.
// Nothing here talks to the lab's server: only the final text lands in the
// textarea, and it is sent when the owner submits the form.
import { h, fill } from "./dom.js";

const CLOUD_KEY = "hal.voice.allowCloud";
const LANG_KEY = "hal.voice.lang";
const LANGS = [["pl-PL", "Polski"], ["en-US", "English"]];

const Recognition = globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition;

export const voiceSupported = () => typeof Recognition === "function";

function insert(textarea, text) {
  const t = text.trim();
  if (!t) return;
  const before = textarea.value;
  const sep = before && !/\s$/.test(before) ? " " : "";
  textarea.value = `${before}${sep}${t}`;
  textarea.dispatchEvent(new Event("input", { bubbles: true }));
}

async function localAvailable(lang) {
  // Newer Chromium exposes SpeechRecognition.available(); older browsers do not.
  if (typeof Recognition?.available !== "function") return "unknown";
  try {
    return await Recognition.available({ langs: [lang], processLocally: true });
  } catch {
    return "unknown";
  }
}

export function dictationControl(textarea) {
  const fallback = h("p", { class: "hint" },
    "Voice input: tap the microphone on your Android keyboard (Gboard voice typing) to dictate into the directive field.");
  if (!voiceSupported()) return fallback;

  const lang = h("select", { "aria-label": "Dictation language" },
    LANGS.map(([v, label]) => h("option", { value: v, selected: (localStorage.getItem(LANG_KEY) || "pl-PL") === v }, label)));
  const cloud = h("input", { type: "checkbox", checked: localStorage.getItem(CLOUD_KEY) === "1" });
  const btn = h("button", { type: "button", class: "mic", "aria-pressed": "false" }, "Dictate");
  const live = h("p", { class: "hint", role: "status", "aria-live": "polite" });
  let rec = null;

  const setLive = (...parts) => fill(live, ...parts);
  const stop = () => { if (rec) rec.stop(); };

  lang.addEventListener("change", () => localStorage.setItem(LANG_KEY, lang.value));
  cloud.addEventListener("change", () => localStorage.setItem(CLOUD_KEY, cloud.checked ? "1" : "0"));

  btn.addEventListener("click", async () => {
    if (rec) { stop(); return; }
    const allowCloud = cloud.checked;
    if (!allowCloud) {
      const state = await localAvailable(lang.value);
      if (state === "unavailable") {
        setLive("On-device recognition is not available for this language in this browser. Use keyboard voice typing, or allow the cloud speech service below.");
        return;
      }
      if (state === "downloadable" && typeof Recognition.install === "function") {
        setLive("Downloading the on-device language pack…");
        try { await Recognition.install({ langs: [lang.value], processLocally: true }); } catch { /* reported by onerror below */ }
      }
    }
    rec = new Recognition();
    rec.lang = lang.value;
    rec.continuous = true;
    rec.interimResults = true;
    if (!allowCloud) {
      if ("processLocally" in rec) rec.processLocally = true;
      else {
        rec = null;
        setLive("This browser cannot guarantee on-device recognition. Use keyboard voice typing, or allow the cloud speech service below.");
        return;
      }
    }
    rec.onresult = (e) => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) insert(textarea, r[0].transcript);
        else interim += r[0].transcript;
      }
      setLive(interim ? `… ${interim}` : "Listening…");
    };
    rec.onerror = (e) => {
      const why = {
        "not-allowed": "Microphone permission was refused.",
        "service-not-allowed": "The speech service is not allowed in this browser.",
        "language-not-supported": "This language is not supported here.",
        "no-speech": "No speech was heard.",
        network: "The cloud speech service could not be reached.",
      }[e.error] || `Dictation stopped (${e.error}).`;
      setLive(why);
    };
    rec.onend = () => {
      rec = null;
      btn.setAttribute("aria-pressed", "false");
      btn.textContent = "Dictate";
      if (live.textContent === "Listening…" || live.textContent.startsWith("…")) setLive("Dictation stopped. Check the text before you submit.");
    };
    try {
      rec.start();
      btn.setAttribute("aria-pressed", "true");
      btn.textContent = "Stop";
      setLive("Listening…");
    } catch (err) {
      rec = null;
      setLive(`Dictation could not start: ${err.message || err}`);
    }
  });

  return h("div", { class: "voice" },
    h("div", { class: "row" }, btn, lang),
    h("label", { class: "check" }, cloud, "Allow the browser's cloud speech service (audio may leave this phone)"),
    live);
}
