import { createAnswerRecognition } from "./speech_input.js?v=quiz-speech-4";

const $ = id => document.getElementById(id);
let session = null, state = null, startedAt = 0, peer = null, stream = null, token = null, submitting = false, speechActive = false, loadingQuizDeck = false, quizIdle = true;
let availableQuizDecks = [], managedDeckId = null;
async function api(url, options = {}) {
  const response = await fetch(url, { ...options, headers: { "Content-Type": "application/json", ...options.headers } });
  if (!response.ok) {
    let message = response.statusText;
    try { message = (await response.json()).detail || message; } catch (_) {}
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return response.json();
}
const post = (url, body) => api(url, { method: "POST", body: JSON.stringify(body) });
function run(fn) { return () => Promise.resolve().then(fn).catch(error => { $("status").textContent = error.message; }); }
async function importDeck(id) {
  try { await post(`/api/import/${encodeURIComponent(id)}`, {}); }
  catch (error) {
    if (!error.message.includes("confirm the update") || !confirm("Update imported deck? Existing sessions are preserved.")) throw error;
    await post(`/api/import/${encodeURIComponent(id)}?confirm_update=true`, {});
  }
}
function renderAvailable(available, container, buttonText, onSelect) {
  container.replaceChildren();
  if (!available.length) {
    const empty = document.createElement("p");
    empty.className = "empty-state";
    empty.textContent = "No approved decks found. In Flash Generator on port 8535, open a deck and choose Approve and export deck, then refresh this folder.";
    container.append(empty);
  }
  for (const deck of available) {
    const row = document.createElement("div");
    row.className = "deck-row";
    const label = document.createElement("span");
    label.textContent = deck.error ? `${deck.id}: ${deck.error}` : `${deck.title} — ${deck.card_count} cards${deck.source ? ` — ${deck.source}` : ""}`;
    row.append(label);
    if (!deck.error && buttonText) {
      const button = document.createElement("button");
      button.textContent = typeof buttonText === "function" ? buttonText(deck) : buttonText;
      button.onclick = run(() => onSelect(deck));
      row.append(button);
    }
    container.append(row);
  }
}
async function refresh() {
  const available = await api("/api/available-decks");
  renderAvailable(available, $("available"), "Import", async deck => {
    await importDeck(deck.id);
    await refresh();
  });
  const decks = await api("/api/decks");
  const previousDeck = $("decks").value;
  $("decks").replaceChildren(...(decks.length ? decks.map(deck => new Option(deck.title, deck.id)) : [new Option("Import a deck to get started", "")]));
  if (decks.some(deck => deck.id === previousDeck)) $("decks").value = previousDeck;
  $("start").disabled = decks.length === 0;
  const sessions = await api("/api/sessions");
  $("sessions").replaceChildren();
  if (!sessions.length) {
    const empty = document.createElement("p");
    empty.className = "empty-state";
    empty.textContent = "Your quiz sessions will appear here.";
    $("sessions").append(empty);
  }
  for (const item of sessions) {
    const button = document.createElement("button");
    button.textContent = `${item.title} — ${item.created_at}${item.finished ? " (finished)" : ""}`;
    button.onclick = run(async () => { session = item.id; await reload(); });
    $("sessions").append(button);
  }
}
function managerButton(label, handler) {
  const button = document.createElement("button");
  button.textContent = label;
  button.onclick = run(handler);
  return button;
}

async function renderCardManager(id = $("decks").value) {
  const container = $("card-manager");
  container.replaceChildren();
  if (!id) {
    managedDeckId = null;
    const empty = document.createElement("p");
    empty.className = "empty-state";
    empty.textContent = "Import a deck first, then choose Manage cards.";
    container.append(empty);
    return;
  }
  managedDeckId = id;
  const cards = await api(`/api/decks/${encodeURIComponent(id)}/cards`);
  if (!cards.length) {
    const empty = document.createElement("p");
    empty.className = "empty-state";
    empty.textContent = "This deck has no cards left. Load a fresh copy from the approved folder.";
    container.append(empty);
    return;
  }
  for (const [index, card] of cards.entries()) {
    const row = document.createElement("div");
    row.className = "managed-card";
    const text = document.createElement("div");
    text.className = "managed-card-text";
    const front = document.createElement("strong");
    front.textContent = `${index + 1}. ${card.front}`;
    const back = document.createElement("span");
    back.textContent = card.back;
    text.append(front, back);
    row.append(
      text,
      managerButton("↑", async () => {
        await post(`/api/decks/${encodeURIComponent(id)}/cards/${encodeURIComponent(card.card_id)}/move`, { direction: "up" });
        await renderCardManager();
      }),
      managerButton("↓", async () => {
        await post(`/api/decks/${encodeURIComponent(id)}/cards/${encodeURIComponent(card.card_id)}/move`, { direction: "down" });
        await renderCardManager();
      }),
      managerButton("Delete", async () => {
        await api(`/api/decks/${encodeURIComponent(id)}/cards/${encodeURIComponent(card.card_id)}`, { method: "DELETE" });
        $("status").textContent = `Deleted flashcard "${card.front}". Saved quiz sessions are kept.`;
        await renderCardManager(id);
      }),
    );
    container.append(row);
  }
}

async function loadQuizDeck(deck) {
  if (loadingQuizDeck) return;
  if (!$("answer-form").hidden && $("answer").value.trim() &&
      !confirm("Your current quiz stays in saved sessions, but your unsubmitted answer will be lost. Continue?")) return;
  loadingQuizDeck = true;
  try {
    await importDeck(deck.id);
    recognition?.cancel();
    if (stream || peer || token) await stopMic();
    session = (await post("/api/sessions", { deck_id: deck.id, policy: state?.policy || $("policy").value })).id;
    await reload();
    $("quiz-deck-loader").hidden = true;
    $("quiz-load").setAttribute("aria-expanded", "false");
    await refresh();
  } finally { loadingQuizDeck = false; }
}

async function deleteQuizDeck(id) {
  const deck = availableQuizDecks.find(item => item.id === id) || { title: id };
  if (!confirm(`Delete quiz deck "${deck.title}" from the quiz library? Saved quiz sessions are kept.`)) return;
  try {
    await api(`/api/decks/${encodeURIComponent(id)}`, { method: "DELETE" });
    availableQuizDecks = availableQuizDecks.filter(item => item.id !== id);
    renderQuizDeckOptions();
    $("status").textContent = `Deleted deck "${deck.title}" from the quiz library. The approved file stays in the folder.`;
  } catch (error) {
    if (!error.message.toLowerCase().includes("not found")) throw error;
    $("status").textContent = `Deck "${deck.title}" is not imported; remove its file from the approved-decks folder to delete it.`;
  }
  await refresh();
}

async function manageCurrentDeck(preferredId = null) {
  let approved = availableQuizDecks.find(deck => !deck.error);
  if (!approved) {
    await refreshQuizDecks();
    approved = availableQuizDecks.find(deck => !deck.error);
  }
  const id = preferredId || $("decks").value || approved?.id;
  if (!id) throw new Error("Choose a deck first.");
  const imported = await api("/api/decks");
  if (!imported.some(deck => deck.id === id)) await importDeck(id);
  await refresh();
  $("decks").value = id;
  $("quiz-deck-loader").hidden = true;
  $("quiz-load").setAttribute("aria-expanded", "false");
  $("library").hidden = false;
  $("quiz").hidden = true;
  await renderCardManager(id);
  $("card-manager").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderQuizDeckOptions() {
  const valid = availableQuizDecks.filter(deck => !deck.error);
  const previous = $("quiz-deck-select").value;
  $("quiz-deck-select").replaceChildren(
    ...(valid.length ? valid.map(deck => new Option(deck.title, deck.id))
      : [new Option("No approved decks found", "")]),
  );
  if (valid.some(deck => deck.id === previous)) $("quiz-deck-select").value = previous;
  $("quiz-load-main").disabled = !valid.length;
  $("quiz-delete-main").disabled = !valid.length;
  $("quiz-manage-main").disabled = !valid.length;
  renderAvailable(availableQuizDecks, $("quiz-available"), "Load quiz", deck => loadQuizDeck(deck));
}

async function refreshQuizDecks() {
  $("quiz-available").textContent = "Loading decks...";
  try {
    availableQuizDecks = await api("/api/available-decks");
    renderQuizDeckOptions();
  } catch (error) {
    $("quiz-available").textContent = "Could not load decks. Try refreshing the folder.";
    throw error;
  }
}
async function reload() {
  const previous = state;
  state = await api(`/api/sessions/${session}`);
  if (quizIdle) {
    for (const control of $("active-quiz").querySelectorAll("button, select, textarea")) control.disabled = false;
    $("speak-input").disabled = !recognition;
    quizIdle = false;
  }
  $("quiz").hidden = false;
  $("library").hidden = true;
  $("deck-title").textContent = state.title;
  $("active-quiz").hidden = state.finished;
  $("progress").textContent = state.finished ? `Finished — ${state.score} correct of ${state.total}` : `Question ${state.index + 1} of ${state.total} — ${state.score} correct`;
  $("progress-bar").max = state.total;
  $("progress-bar").value = state.finished ? state.total : state.index;
  $("question").textContent = state.question || "";
  $("source").textContent = state.source_page_start ? `Source page ${state.source_page_start}${state.source_page_end && state.source_page_end !== state.source_page_start ? `–${state.source_page_end}` : ""}` : "";
  $("card").hidden = !state.panel_visible || state.finished;
  $("card-hidden").hidden = state.panel_visible || state.finished;
  $("toggle").textContent = state.panel_visible ? "Hide card" : "Show card";
  $("card-front").textContent = state.question || "";
  $("card-back").textContent = state.answer || "";
  $("card-back").hidden = !state.answer;
  $("answer-placeholder").hidden = !!state.answer;
  $("answer-placeholder").textContent = state.policy === "after_grading"
    ? "Hidden until grading is complete."
    : "Hidden until you reveal the answer.";
  const feedback = state.retry_feedback || state.feedback;
  const canAnswer = !state.finished && (!feedback || (!feedback.correct && !state.feedback?.skipped));
  $("feedback").textContent = feedback ? `${feedback.correct ? "Correct" : "Not correct"}\nYour answer: ${feedback.response}${state.answer ? `\nExpected: ${state.answer}` : ""}${state.explanation ? `\n${state.explanation}` : ""}` : "";
  $("answer-form").hidden = !canAnswer;
  $("speak-input").hidden = !canAnswer;
  $("clear-answer").hidden = !canAnswer;
  $("speak-answer").hidden = state.finished || !state.answer;
  $("next").hidden = state.finished || !state.feedback;
  $("skip").hidden = state.finished || !!state.feedback;
  $("toggle").hidden = state.finished;
  $("reveal").hidden = state.finished || !!state.answer || (state.policy === "after_grading" && !state.feedback);
  $("hide-answer").hidden = state.finished || !state.answer;
  $("missed").hidden = !state.finished || !state.missed;
  if (!previous || previous.id !== state.id || previous.index !== state.index) {
    startedAt = Date.now();
    $("answer").value = "";
  }
  $("results").replaceChildren();
  if (state.finished) {
    recognition?.cancel();
    const results = await api(`/api/quiz/sessions/${session}/results`);
    const summary = document.createElement("p");
    summary.textContent = `${results.score} / ${results.total} correct, ${results.skipped} skipped`;
    $("results").append(summary);
    for (const item of results.results) {
      const line = document.createElement("p");
      line.textContent = `${item.question} — ${item.skipped ? "Skipped" : item.correct ? "Correct" : "Incorrect"}; your answer: ${item.response || "(none)"}; expected: ${item.correct_answer}`;
      $("results").append(line);
    }
  }
}
async function action(name) {
  if (["next", "skip", "finish"].includes(name)) recognition?.cancel();
  await post(`/api/sessions/${session}/action`, { action: name, card_id: state.card_id });
  await reload(); await refresh();
}
$("refresh").onclick = run(refresh);
$("quiz-load").onclick = run(async () => {
  const opening = $("quiz-deck-loader").hidden;
  $("quiz-deck-loader").hidden = !opening;
  $("quiz-load").setAttribute("aria-expanded", String(opening));
  if (opening) await refreshQuizDecks();
});
$("quiz-refresh-decks").onclick = run(refreshQuizDecks);
$("quiz-load-main").onclick = run(async () => {
  const deck = availableQuizDecks.find(item => item.id === $("quiz-deck-select").value);
  if (!deck) throw new Error("Choose an approved deck to load.");
  await loadQuizDeck(deck);
});
$("quiz-delete-main").onclick = run(async () => {
  const id = $("quiz-deck-select").value;
  if (!id) throw new Error("Choose a deck to delete.");
  await deleteQuizDeck(id);
});
$("manage-cards").onclick = run(() => manageCurrentDeck());
$("quiz-manage-main").onclick = run(() => manageCurrentDeck($("quiz-deck-select").value));
$("delete-imported").onclick = run(async () => {
  const id = $("decks").value;
  if (!id) throw new Error("Import a deck first.");
  const title = $("decks").selectedOptions[0]?.textContent || id;
  if (!confirm(`Delete imported deck "${title}"? Saved quiz sessions are kept.`)) return;
  await api(`/api/decks/${encodeURIComponent(id)}`, { method: "DELETE" });
  $("status").textContent = `Deleted deck "${title}" from the quiz library. The approved file stays in the folder.`;
  managedDeckId = null;
  $("card-manager").replaceChildren();
  availableQuizDecks = availableQuizDecks.filter(item => item.id !== id);
  if (!$("quiz-deck-loader").hidden) renderQuizDeckOptions();
  await refresh();
});
$("legacy").onchange = run(async () => {
  const file = $("legacy").files[0];
  if (!file) return;
  const form = new FormData(); form.append("file", file);
  const response = await fetch("/api/legacy", { method: "POST", body: form });
  if (!response.ok) throw new Error((await response.json()).detail || "Import failed.");
  $("legacy").value = "";
  await refresh();
});
$("start").onclick = run(async () => {
  localStorage.setItem("quiz-answer-policy", $("policy").value);
  session = (await post("/api/sessions", { deck_id: $("decks").value, policy: $("policy").value })).id;
  await reload(); await refresh();
});
$("policy").value = localStorage.getItem("quiz-answer-policy") || "exam";
$("exit").onclick = run(async () => {
  recognition?.cancel();
  $("quiz-deck-loader").hidden = true;
  $("quiz-load").setAttribute("aria-expanded", "false");
  $("quiz").hidden = true;
  $("library").hidden = false;
  session = null; state = null;
  await refresh();
});
$("answer-form").onsubmit = event => {
  event.preventDefault();
  if (submitting) return;
  run(async () => {
    submitting = true; $("submit-answer").disabled = true;
    try {
      const text = $("answer").value.trim();
      const command = await post("/api/tutor/voice-command", { text });
      if (command.action === "next") { await action("skip"); return; }
      const answerSession = session, answerCard = state.card_id;
      const endpoint = state.feedback ? "retry" : "answer";
      await post(`/api/sessions/${answerSession}/${endpoint}`, { response: text, card_id: answerCard, elapsed_ms: Date.now() - startedAt });
      if (session !== answerSession || state?.card_id !== answerCard) return;
      await reload();
      if (session !== answerSession || state?.card_id !== answerCard) return;
      const feedback = state.retry_feedback || state.feedback;
      if (!feedback.correct) $("answer").value = "";
      await speak(feedback.correct ? `Correct. Your answer: ${feedback.response}` : "Please try again.");
    } finally { submitting = false; $("submit-answer").disabled = speechActive; }
  })();
};
for (const name of ["next", "skip", "finish", "reveal"]) $(name).onclick = run(() => action(name));
$("toggle").onclick = run(() => action("toggle_card"));
$("hide-answer").onclick = run(() => action("hide_answer"));
$("missed").onclick = run(async () => {
  session = (await post("/api/sessions", { deck_id: state.deck_id, policy: state.policy, missed_session_id: session })).id;
  await reload(); await refresh();
});
async function speak(text) {
  if (!text) throw new Error("No text available to play.");
  const response = await fetch("/api/voice/synthesize", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, voice: $("voice-select").value || null }) });
  if (!response.ok) throw new Error("Piper playback is unavailable.");
  const url = URL.createObjectURL(await response.blob());
  const audio = new Audio(url);
  const release = () => URL.revokeObjectURL(url);
  audio.onended = release;
  audio.onerror = release;
  try { await audio.play(); }
  catch (error) { release(); throw error; }
}
async function loadVoices() {
  const health = await api("/api/voice/health");
  const voices = await api("/api/voice/voices");
  $("voice-select").replaceChildren(new Option("Piper default voice", ""));
  for (const name of Object.keys(voices)) $("voice-select").add(new Option(name, name));
  $("voice-select").value = localStorage.getItem("quiz-piper-voice") || "";
  $("voice-status").textContent = `Piper: ${health.status || "available"}`;
}
$("load-voices").onclick = run(loadVoices);
$("voice-select").onchange = () => localStorage.setItem("quiz-piper-voice", $("voice-select").value);
$("speak-question").onclick = run(() => speak(state?.question));
$("speak-answer").onclick = run(() => speak(state?.feedback ? `${state.feedback.correct ? "Correct." : "Not correct."} ${state.answer || ""}` : state?.answer));
const recognition = createAnswerRecognition({
  onTranscript(text) { $("answer").value = text; $("answer").focus(); },
  onStatus(text) { $("speech-status").textContent = text; },
  onActive(active) {
    speechActive = active;
    $("speak-input").disabled = active;
    $("speak-input").classList.toggle("is-listening", active);
    $("stop-speech").hidden = !active;
    $("cancel-speech").hidden = !active;
    $("answer").readOnly = active;
    $("submit-answer").disabled = active || submitting;
    if (!active && session && !state?.finished) $("answer").focus();
  },
});
for (const control of $("active-quiz").querySelectorAll("button, select, textarea")) control.disabled = true;
if (!recognition) {
  $("speak-input").disabled = true;
  $("speech-status").textContent = "Speech recognition is not supported by this browser; type your answer.";
}
$("speak-input").onclick = () => recognition?.start();
$("clear-answer").onclick = () => {
  recognition?.cancel();
  $("answer").value = "";
  $("answer").focus();
};
$("stop-speech").onclick = () => recognition?.stop();
$("cancel-speech").onclick = () => recognition?.cancel();
async function stopMic() {
  if (stream) stream.getTracks().forEach(track => track.stop());
  if (peer) peer.close();
  peer = stream = null;
  if (token) { const old = token; token = null; await api(`/api/webrtc/${encodeURIComponent(old)}`, { method: "DELETE" }); }
  $("mic-status").textContent = "Microphone stopped.";
}
$("mic-start").onclick = run(async () => {
  if (!session || state.finished) throw new Error("Start or resume a quiz first.");
  if (peer) throw new Error("Microphone is already active.");
  try {
    const device = $("mic-device").value;
    stream = await navigator.mediaDevices.getUserMedia({ audio: device ? { deviceId: { exact: device } } : true });
    const devices = await navigator.mediaDevices.enumerateDevices();
    $("mic-device").replaceChildren(new Option("Default microphone", ""));
    for (const item of devices.filter(item => item.kind === "audioinput")) {
      $("mic-device").add(new Option(item.label || `Microphone ${$("mic-device").length}`, item.deviceId));
    }
    $("mic-device").value = device;
    peer = new RTCPeerConnection({ iceServers: [] });
    stream.getTracks().forEach(track => peer.addTrack(track, stream));
    peer.onconnectionstatechange = () => { $("mic-status").textContent = `WebRTC: ${peer?.connectionState || "closed"}; transcription disabled.`; };
    await peer.setLocalDescription(await peer.createOffer());
    await new Promise(resolve => {
      if (peer.iceGatheringState === "complete") return resolve();
      peer.addEventListener("icegatheringstatechange", () => { if (peer.iceGatheringState === "complete") resolve(); });
    });
    const result = await post("/api/webrtc/offer", { session_id: session, sdp: peer.localDescription.sdp, type: peer.localDescription.type });
    token = result.token;
    await peer.setRemoteDescription({ sdp: result.sdp, type: result.type });
  } catch (error) {
    await stopMic(); throw error;
  }
});
$("mic-stop").onclick = run(stopMic);
$("mic-mute").onclick = run(() => {
  if (!stream) throw new Error("Microphone is not active.");
  const track = stream.getAudioTracks()[0]; track.enabled = !track.enabled;
  $("mic-status").textContent = track.enabled ? "Microphone unmuted; transcription disabled." : "Microphone muted.";
});
window.addEventListener("pagehide", () => {
  recognition?.cancel();
  if (stream) stream.getTracks().forEach(track => track.stop());
  if (peer) peer.close();
  if (token) fetch(`/api/webrtc/${encodeURIComponent(token)}`, { method: "DELETE", keepalive: true });
});
refresh().catch(error => { $("status").textContent = error.message; });
