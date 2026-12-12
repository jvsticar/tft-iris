// IRIS's voice: reads replies aloud with the voices built into Windows (Web Speech API).
(() => {
const synth = window.speechSynthesis;
let enabled = false, voiceName = "";

function plain(md) {
  return md
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/^\s*\|.*\|\s*$/gm, " ")          // tables don't read well
    .replace(/[*_`#>]/g, "")
    .replace(/\[(.*?)\]\(.*?\)/g, "$1")
    .replace(/^\s*[-•]\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

// Prefer natural-sounding female English voices when nothing is chosen.
const PREFERRED = [/Aria.*Natural/i, /Jenny.*Natural/i, /Natural.*English/i, /Zira/i, /Female/i, /English/i];
function pickVoice() {
  const voices = synth ? synth.getVoices() : [];
  if (voiceName) { const v = voices.find(v => v.name === voiceName); if (v) return v; }
  for (const re of PREFERRED) { const v = voices.find(v => re.test(v.name) && /^en/i.test(v.lang)); if (v) return v; }
  return voices.find(v => /^en/i.test(v.lang)) || voices[0];
}

function speak(md) {
  if (!synth) return;
  synth.cancel();
  const text = plain(md);
  if (!text) return;
  // Long replies are split so the browser doesn't cut them off.
  const parts = text.match(/[^.!?]+[.!?]*\s*/g) || [text];
  let chunk = "";
  const voice = pickVoice();
  const flush = () => {
    if (!chunk.trim()) return;
    const u = new SpeechSynthesisUtterance(chunk);
    if (voice) u.voice = voice;
    u.rate = 1.05; u.pitch = 1.05;
    synth.speak(u); chunk = "";
  };
  for (const p of parts) { if ((chunk + p).length > 220) flush(); chunk += p; }
  flush();
}

window.irisVoice = {
  supported: !!synth,
  configure(on, name) { enabled = !!on; voiceName = name || ""; if (!enabled) synth?.cancel(); },
  get enabled() { return enabled; },
  speak, stop: () => synth?.cancel(),
  replyDone(md) { if (enabled) speak(md); },
  voices: () => (synth ? synth.getVoices() : []).filter(v => /^en/i.test(v.lang)).map(v => v.name),
  onVoicesChanged(fn) { if (synth) synth.onvoiceschanged = fn; },
};
})();
