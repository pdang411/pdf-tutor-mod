export function createAnswerRecognition({ onTranscript, onStatus, onActive }) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return null;
  const recognition = new Recognition();
  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.lang = navigator.language || "en-US";
  let heard = false;
  let failure = false;
  recognition.onstart = () => { heard = false; failure = false; onActive(true); onStatus("Listening…"); };
  recognition.onresult = event => {
    const text = event.results?.[0]?.[0]?.transcript?.trim() || "";
    if (text) { heard = true; onTranscript(text); onStatus(`Heard: ${text}`); }
  };
  recognition.onerror = event => {
    failure = true;
    onStatus(`Speech recognition failed: ${event.error}. You can type your answer.`);
  };
  recognition.onend = () => {
    onActive(false);
    if (!heard && !failure) onStatus("No speech detected. Try again or type your answer.");
  };
  return {
    start() {
      try { recognition.start(); }
      catch (error) { onActive(false); onStatus(`Could not start speech recognition: ${error.message}`); }
    },
    stop() { recognition.abort(); },
  };
}
