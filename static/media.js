// Step 7: shared helpers for photos 📷, voice 🎤, and read-aloud 🔊 (used by the chat, agent, and classifier pages).

// Turn a picked file into {mime_type, data(base64)} for our API.
function fileToMedia(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ mime_type: file.type, data: String(reader.result).split(",")[1] });
    reader.onerror = () => reject(new Error("Could not read the file"));
    reader.readAsDataURL(file);
  });
}

// Microphone: first click starts recording, second click stops and returns the transcribed text.
const Voice = {
  recorder: null,
  chunks: [],
  async toggle(button, onText) {
    if (this.recorder && this.recorder.state === "recording") {
      this.recorder.stop();
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (e) {
      onText(null, "Microphone permission was denied.");
      return;
    }
    this.chunks = [];
    this.recorder = new MediaRecorder(stream);
    this.recorder.ondataavailable = (e) => this.chunks.push(e.data);
    this.recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      button.textContent = "⏳";
      try {
        const blob = new Blob(this.chunks, { type: this.recorder.mimeType || "audio/webm" });
        const media = await fileToMedia(blob);
        const res = await fetch("/api/transcribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ audio: media }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Could not transcribe");
        onText(data.text, null);
      } catch (e) {
        onText(null, e.message);
      } finally {
        button.textContent = "🎤";
      }
    };
    this.recorder.start();
    button.textContent = "⏹️";
  },
};

// Read an answer aloud with the browser's own voice (free, no server).
function speak(text) {
  if (!("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const u = new SpeechSynthesisUtterance(text.replace(/\(Source:[^)]*\)/g, ""));
  u.lang = "en-IN";
  window.speechSynthesis.speak(u);
}

// Add a small 🔊 button to an answer bubble.
function addSpeakButton(bubble, text) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = "🔊";
  b.title = "Read aloud";
  b.style.cssText = "border:0;background:none;cursor:pointer;font-size:1rem;margin-left:6px;";
  b.onclick = () => speak(text);
  bubble.appendChild(b);
}
