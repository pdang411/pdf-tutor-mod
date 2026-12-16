export function createAnswerRecognition({ onTranscript, onStatus, onActive }) {
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return null;

  let recognition = null, active = false, stopping = false;
  let finalText = "", sessionFinal = "", interimText = "", endMessage = "";
  let restartTimer = null, finishTimer = null;

  const join = (...parts) => parts.filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
  function clearTimers() {
    clearTimeout(restartTimer);
    clearTimeout(finishTimer);
    restartTimer = finishTimer = null;
  }
  function publish() {
    onTranscript(join(finalText, sessionFinal, interimText));
  }
  function finish(message) {
    if (!active) return;
    active = false;
    clearTimers();
    interimText = "";
    publish();
    onActive(false);
    onStatus(message || (join(finalText, sessionFinal)
      ? "Recording finished. Review your answer before submitting."
      : "No finalized speech detected. Try again or type your answer."));
  }
  function startSession() {
    const rec = new Recognition();
    recognition = rec;
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.lang = navigator.language || "en-US";
    rec.onstart = () => {
      if (active && recognition === rec && !stopping) onStatus("Listening… speak your complete answer.");
    };
    rec.onresult = event => {
      if (!active || recognition !== rec) return;
      const finals = [], interims = [];
      for (let i = 0; i < event.results.length; i++) {
        const result = event.results[i];
        const text = result[0]?.transcript?.trim() || "";
        if (text) (result.isFinal ? finals : interims).push(text);
      }
      sessionFinal = join(...finals);
      interimText = join(...interims);
      publish();
    };
    rec.onerror = event => {
      if (!active || recognition !== rec || (stopping && event.error === "aborted")) return;
      if (event.error === "no-speech") {
        onStatus("No speech detected in this segment. Keep speaking or stop recording.");
        return;
      }
      stopping = true;
      endMessage = `Speech recognition failed: ${event.error}. Review captured text.`;
      onStatus(endMessage);
      finishTimer = setTimeout(() => finish(endMessage), 5000);
    };
    rec.onend = () => {
      if (!active || recognition !== rec) return;
      recognition = null;
      interimText = "";
      if (stopping) {
        finish(endMessage);
        return;
      }
      finalText = join(finalText, sessionFinal);
      sessionFinal = "";
      publish();
      onStatus("Reconnecting speech recognition…");
      restartTimer = setTimeout(() => {
        restartTimer = null;
        if (!active || stopping) return;
        try { startSession(); }
        catch (error) { finish(`Could not resume speech recognition: ${error.message}. Review captured text.`); }
      }, 350);
    };
    rec.start();
  }
  function stop() {
    if (!active || stopping) return;
    stopping = true;
    clearTimeout(restartTimer);
    onStatus("Finishing recognition…");
    if (!recognition) {
      finish(endMessage);
      return;
    }
    try {
      finishTimer = setTimeout(() => finish(endMessage || "Recording stopped. Review captured text."), 5000);
      recognition.stop();
    } catch (error) {
      finish(`Could not finish speech recognition: ${error.message}. Review captured text.`);
    }
  }
  return {
    start() {
      if (active) return;
      clearTimers();
      finalText = sessionFinal = interimText = endMessage = "";
      stopping = false;
      active = true;
      try {
        startSession();
        onActive(true);
        onStatus("Starting microphone…");
      } catch (error) {
        active = false;
        recognition = null;
        clearTimers();
        onActive(false);
        onStatus(`Could not start speech recognition: ${error.message}`);
      }
    },
    stop,
    cancel() {
      if (!active) return;
      active = false;
      clearTimers();
      const rec = recognition;
      recognition = null;
      finalText = sessionFinal = interimText = "";
      let message = "Recording cancelled.";
      if (rec) {
        try { rec.abort(); }
        catch (error) { message = `Could not cancel speech recognition: ${error.message}`; }
      }
      onTranscript("");
      onActive(false);
      onStatus(message);
    },
  };
}
