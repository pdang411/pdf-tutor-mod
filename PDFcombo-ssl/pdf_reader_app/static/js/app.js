/* PDF Audiobook Reader — GUI controller (no Streamlit, separate from pdf-tutor). */
const $ = (selector) => document.querySelector(selector);

const pdfjs = window.pdfjsLib;
if (!pdfjs) throw new Error("PDF.js could not be loaded.");
pdfjs.GlobalWorkerOptions.workerSrc = "/vendor/pdfjs/pdf.worker.min.js";

const state = {
  doc: null,
  opened: [],
  bookmarks: [],
  pdf: null,
  renderTask: null,
  page: 1,
  scale: 1.2,
  pageText: "",
  textPage: 0,
  textRequest: 0,
  useOcr: false,
  audioUrl: null,
  audioGeneration: 0,
  audioAbort: null,
  words: [],
  wordSpans: [],
  timestamps: [],
  recognition: null,
  handsFree: false,
};

/* ------------------------------------------------------------------ helpers */
function showError(message) {
  const banner = $("#global-error");
  banner.textContent = message;
  banner.hidden = false;
}

function clearError() {
  $("#global-error").hidden = true;
}

function setStatus(message) {
  $("#reader-status").textContent = message;
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      detail = body.detail || detail;
    } catch (_) { /* non-JSON error */ }
    throw new Error(detail);
  }
  if (response.status === 204) return null;
  return response.json();
}

function postJson(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function setMode(mode) {
  document.querySelectorAll(".tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.mode === mode);
  });
  document.querySelectorAll(".mode-panel").forEach((panel) => {
    panel.hidden = panel.id !== `panel-${mode}`;
  });
}

/* ------------------------------------------- side panel collapse / slide */
const SIDE_PANELS = {
  left: {
    shell: ".library-panel", toggle: "#toggle-library", rail: "#rail-library",
    min: 150, max: 520, fallback: 230,
  },
  right: {
    shell: ".audio-panel", toggle: "#toggle-audio", rail: "#rail-audio",
    min: 220, max: 620, fallback: 340,
  },
};

function sideWidth(side) {
  const value = getComputedStyle(document.documentElement)
    .getPropertyValue(`--${side}-expanded-w`).trim();
  return parseFloat(value) || SIDE_PANELS[side].fallback;
}

function setSideWidth(side, width) {
  const rule = SIDE_PANELS[side];
  const px = Math.round(Math.min(rule.max, Math.max(rule.min, width)));
  document.documentElement.style.setProperty(`--${side}-expanded-w`, `${px}px`);
  try { localStorage.setItem(`pdfReader.${side}Width`, String(px)); } catch (_) { /* storage unavailable */ }
}

function setPanelCollapsed(side, collapsed) {
  const rule = SIDE_PANELS[side];
  document.body.classList.toggle(`${side}-collapsed`, collapsed);
  $(rule.shell).classList.toggle("collapsed", collapsed);
  const toggle = $(rule.toggle);
  const rail = $(rule.rail);
  toggle.hidden = collapsed;
  rail.hidden = !collapsed;
  toggle.setAttribute("aria-expanded", String(!collapsed));
  toggle.setAttribute("aria-label", `${collapsed ? "Expand" : "Collapse"} ${side} panel`);
  try { localStorage.setItem(`pdfReader.${side}Collapsed`, collapsed ? "1" : "0"); } catch (_) { /* storage unavailable */ }
}

function initSidePanels() {
  for (const side of ["left", "right"]) {
    const rule = SIDE_PANELS[side];
    const toggle = $(rule.toggle);
    const rail = $(rule.rail);

    try {
      const savedWidth = Number(localStorage.getItem(`pdfReader.${side}Width`));
      if (savedWidth) setSideWidth(side, savedWidth);
      if (localStorage.getItem(`pdfReader.${side}Collapsed`) === "1") {
        setPanelCollapsed(side, true);
      }
    } catch (_) { /* storage unavailable */ }

    let startX = 0;
    let startWidth = 0;
    let dragging = false;
    let moved = false;

    toggle.addEventListener("pointerdown", (event) => {
      if (event.button !== 0) return;
      startX = event.clientX;
      startWidth = sideWidth(side);
      dragging = true;
      moved = false;
      document.body.classList.add("resizing");
      try { toggle.setPointerCapture(event.pointerId); } catch (_) { /* no active pointer */ }
    });
    toggle.addEventListener("pointermove", (event) => {
      if (!dragging) return;
      const delta = event.clientX - startX;
      if (!moved && Math.abs(delta) < 4) return;
      moved = true;
      setSideWidth(side, startWidth + (side === "left" ? delta : -delta));
    });
    const stopDrag = (event) => {
      if (!dragging) return;
      dragging = false;
      document.body.classList.remove("resizing");
      if (toggle.hasPointerCapture(event.pointerId)) toggle.releasePointerCapture(event.pointerId);
    };
    toggle.addEventListener("pointerup", stopDrag);
    toggle.addEventListener("pointercancel", stopDrag);
    toggle.addEventListener("click", () => {
      if (moved) { moved = false; return; }
      setPanelCollapsed(side, true);
    });
    rail.addEventListener("click", () => {
      moved = false;
      setPanelCollapsed(side, false);
    });
  }
}

function voiceSettings() {
  const speakerValue = $("#voice-select").value;
  const config = state.voices?.[speakerValue];
  let speakerId = null;
  if (config && Number(config.num_speakers) > 1) {
    const map = config.speaker_id_map;
    if (map && Object.keys(map).length) {
      speakerId = Number(map[Object.keys(map)[0]]);
    }
  }
  return {
    voice: speakerValue || null,
    speaker_id: speakerId,
    length_scale: Number($("#length-scale").value),
    noise_scale: Number($("#noise-scale").value),
    noise_w_scale: Number($("#noise-w").value),
  };
}

/* ------------------------------------------------------------------ library */
function renderLocalList(items) {
  const list = $("#local-list");
  list.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No PDFs in the server folder.";
    list.append(empty);
    return;
  }
  for (const item of items) {
    const button = document.createElement("button");
    button.className = "library-item";
    const name = document.createElement("strong");
    name.textContent = item.name;
    const meta = document.createElement("small");
    meta.textContent = `${(item.size / 1048576).toFixed(1)} MB`;
    button.append(name, meta);
    button.addEventListener("click", async () => {
      try {
        setStatus(`Opening ${item.name}…`);
        const doc = await postJson("/api/documents/local", { path: item.path });
        await openDocument(doc);
      } catch (error) {
        showError(error.message);
      }
    });
    list.append(button);
  }
}

function renderOpenedList() {
  const list = $("#library-list");
  list.replaceChildren();
  if (!state.opened.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "Your documents will appear here.";
    list.append(empty);
    return;
  }
  for (const doc of state.opened) {
    const button = document.createElement("button");
    button.className = `library-item${state.doc?.id === doc.id ? " selected" : ""}`;
    const name = document.createElement("strong");
    name.textContent = doc.name;
    const meta = document.createElement("small");
    meta.textContent = `${doc.page_count} pages`;
    button.append(name, meta);
    button.addEventListener("click", () => openDocument(doc).catch((e) => showError(e.message)));
    list.append(button);
  }
}

function renderOutline() {
  const list = $("#outline-list");
  list.replaceChildren();
  if (!state.bookmarks.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "No chapters in this PDF.";
    list.append(empty);
    return;
  }
  for (const bookmark of state.bookmarks) {
    const button = document.createElement("button");
    button.className = "library-item";
    const name = document.createElement("strong");
    name.textContent = `${"— ".repeat(Math.max(0, bookmark.level - 1))}${bookmark.title}`;
    const meta = document.createElement("small");
    meta.textContent = `Page ${bookmark.page + 1}`;
    button.append(name, meta);
    button.addEventListener("click", () => movePage(bookmark.page + 1).catch((e) => showError(e.message)));
    list.append(button);
  }
}

async function refreshLibrary() {
  const items = await api("/api/documents/local");
  renderLocalList(items);
  renderOpenedList();
}

/* ------------------------------------------------------------------ reader */
async function openDocument(doc) {
  clearError();
  state.doc = doc;
  state.bookmarks = doc.bookmarks || [];
  state.page = 1;
  state.pageText = "";
  state.textPage = 0;
  resetAudio();
  $("#document-title").textContent = doc.name;
  $("#reader-empty").hidden = true;
  $("#pdf-stage").hidden = false;
  $("#text-view").hidden = true;
  $("#reader-footer").hidden = false;
  $("#delete-document").hidden = false;
  $("#toggle-text").setAttribute("aria-pressed", "false");
  $("#page-total").textContent = `/ ${doc.page_count}`;
  $("#page-number").max = doc.page_count;
  $("#page-number").value = 1;
  $("#page-status").textContent = "Page 1";
  renderOutline();
  renderOpenedList();
  setStatus(`Loading ${doc.name}…`);
  try {
    state.pdf = await pdfjs.getDocument(`/api/documents/${doc.id}/file`).promise;
    await renderPage();
    setStatus(`Loaded ${doc.name} — ${doc.page_count} pages.`);
  } catch (error) {
    showError(`Could not open PDF: ${error.message}`);
  }
}

async function renderPage() {
  if (!state.pdf) return;
  if (state.renderTask) state.renderTask.cancel();
  const page = await state.pdf.getPage(state.page);
  const viewport = page.getViewport({ scale: state.scale });
  const pixelRatio = Math.min(window.devicePixelRatio || 1, 1.5);
  const canvas = $("#pdf-canvas");
  canvas.width = Math.floor(viewport.width * pixelRatio);
  canvas.height = Math.floor(viewport.height * pixelRatio);
  canvas.style.width = `${viewport.width}px`;
  canvas.style.height = `${viewport.height}px`;
  $("#pdf-page").style.width = `${viewport.width}px`;
  $("#pdf-page").style.height = `${viewport.height}px`;
  const context = canvas.getContext("2d");
  context.setTransform(pixelRatio, 0, 0, pixelRatio, 0, 0);

  const textLayer = $("#pdf-text-layer");
  textLayer.replaceChildren();
  state.renderTask = page.render({ canvasContext: context, viewport });
  try {
    await state.renderTask.promise;
  } catch (error) {
    if (error.name !== "RenderingCancelledException") throw error;
    return;
  }
  const content = await page.getTextContent();
  for (const item of content.items) {
    if (!item.str) continue;
    const transform = pdfjs.Util.transform(viewport.transform, item.transform);
    const angle = Math.atan2(transform[1], transform[0]);
    const height = Math.hypot(transform[2], transform[3]);
    const span = document.createElement("span");
    span.textContent = item.str;
    span.style.left = `${transform[4]}px`;
    span.style.top = `${transform[5] - height}px`;
    span.style.fontSize = `${height}px`;
    span.style.fontFamily = content.styles[item.fontName]?.fontFamily || "sans-serif";
    if (angle) span.style.transform = `rotate(${angle}rad)`;
    textLayer.append(span);
  }
  await loadPageText();
}

async function movePage(page) {
  if (!state.doc) return;
  const nextPage = Math.max(1, Math.min(Number(page) || 1, state.doc.page_count));
  // Any page change discards the previous page's recording so it cannot replay.
  if (nextPage !== state.page) resetAudio();
  state.page = nextPage;
  state.pageText = "";
  state.textPage = 0;
  $("#page-number").value = state.page;
  $("#page-status").textContent = `Page ${state.page}`;
  await renderPage();
}

async function loadPageText() {
  if (!state.doc) return;
  const page = state.page;
  const request = state.textRequest + 1;
  state.textRequest = request;
  const url = `/api/documents/${state.doc.id}/pages/${page}?ocr=${state.useOcr}`;
  const text = (await api(url)).text || "";
  // Ignore a late response if the page changed or a newer request was made.
  if (page !== state.page || request !== state.textRequest) return;
  state.pageText = text;
  state.textPage = page;
  $("#page-text").textContent = text || "(No extractable text on this page.)";
  setStatus(`Page ${page}: ${text.length} characters of text.`);
}

/* ------------------------------------------------------------------- audio */
function buildSyncText(text) {
  const container = $("#sync-text");
  container.replaceChildren();
  state.words = text.split(/\s+/).filter(Boolean);
  state.wordSpans = [];
  state.timestamps = [];
  if (!state.words.length) {
    const note = document.createElement("p");
    note.className = "muted small-text";
    note.textContent = "No words to highlight.";
    container.append(note);
    return;
  }
  const fragment = document.createDocumentFragment();
  state.words.forEach((word, index) => {
    const span = document.createElement("span");
    span.className = "word";
    span.dataset.idx = index;
    span.textContent = word;
    fragment.append(span, document.createTextNode(" "));
  });
  container.append(fragment);
  state.wordSpans = Array.from(container.querySelectorAll(".word"));
}

function computeTimestamps(duration) {
  const total = state.words.reduce((sum, word) => sum + word.length, 0) || 1;
  let used = 0;
  state.timestamps = state.words.map((word) => {
    const at = (used / total) * duration;
    used += word.length;
    return at;
  });
}

function highlightWord(time) {
  if (!state.wordSpans.length || !state.timestamps.length) return;
  let index = 0;
  for (let i = 0; i < state.timestamps.length; i += 1) {
    if (time >= state.timestamps[i]) index = i;
    else break;
  }
  state.wordSpans.forEach((span, i) => {
    span.classList.toggle("active", time > 0 && i === index);
  });
}

function clearHighlight() {
  state.wordSpans.forEach((span) => span.classList.remove("active"));
}

function resetAudio() {
  // Invalidate and cancel any synthesis request still in flight for the old page
  // so its audio is never delivered or kept in memory.
  state.audioGeneration += 1;
  if (state.audioAbort) {
    state.audioAbort.abort();
    state.audioAbort = null;
  }

  const audio = $("#audio-player");
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  audio.hidden = true;

  if (state.audioUrl) {
    URL.revokeObjectURL(state.audioUrl);
    state.audioUrl = null;
  }

  $("#stop-audio").hidden = true;
  const download = $("#download-wav");
  download.hidden = true;
  download.removeAttribute("href");
  download.removeAttribute("download");

  const note = document.createElement("p");
  note.className = "muted small-text";
  note.textContent = "Word-by-word highlighting appears here while audio plays.";
  $("#sync-text").replaceChildren(note);
  state.words = [];
  state.wordSpans = [];
  state.timestamps = [];
}

async function readPage() {
  if (!state.doc) throw new Error("Choose a PDF first.");
  // Pressing Read always deletes the previous recording and its buffer first.
  resetAudio();
  const token = state.audioGeneration;
  const controller = new AbortController();
  state.audioAbort = controller;
  try {
    if (state.textPage !== state.page) await loadPageText();
    // A newer Read press or page flip superseded this request while text loaded.
    if (token !== state.audioGeneration) return;
    if (state.textPage !== state.page) throw new Error("This page is still loading. Try again.");
    if (!state.pageText.trim()) throw new Error("No text on this page. Try 'OCR page'.");
    const page = state.page;
    const text = state.pageText;
    const button = $("#read-page");
    button.disabled = true;
    setStatus("Generating audio…");
    try {
      const response = await fetch("/api/synthesize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          text,
          rate: Number($("#rate").value),
          ...voiceSettings(),
        }),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || "Audio generation failed");
      }
      const blob = await response.blob();
      // The page was flipped or Read was pressed again while this request ran.
      if (token !== state.audioGeneration || controller.signal.aborted) return;
      if (state.audioUrl) URL.revokeObjectURL(state.audioUrl);
      state.audioUrl = URL.createObjectURL(blob);
      const audio = $("#audio-player");
      audio.src = state.audioUrl;
      audio.hidden = false;
      $("#stop-audio").hidden = false;
      const download = $("#download-wav");
      download.href = state.audioUrl;
      download.download = `page-${page}.wav`;
      download.hidden = false;
      if ($("#sync-toggle").checked) {
        buildSyncText(text);
        // Metadata can arrive before the word spans exist, so compute now too.
        if (Number.isFinite(audio.duration) && audio.duration > 0) {
          computeTimestamps(audio.duration);
        }
      } else {
        $("#sync-text").replaceChildren();
        state.wordSpans = [];
      }
      try {
        await audio.play();
      } catch (error) {
        // resetAudio() pauses the player if the page changes during play().
        if (error.name !== "AbortError") throw error;
      }
      setStatus(`Reading page ${page}.`);
    } finally {
      button.disabled = false;
    }
  } catch (error) {
    if (error.name === "AbortError") return;
    throw error;
  } finally {
    if (state.audioAbort === controller) state.audioAbort = null;
  }
}

/* ---------------------------------------------------------- voice commands */
async function speakText(text) {
  const token = state.audioGeneration + 1;
  state.audioGeneration = token;
  const response = await fetch("/api/synthesize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, rate: Number($("#rate").value), ...voiceSettings() }),
  });
  if (!response.ok) throw new Error("Could not synthesize reply");
  const blob = await response.blob();
  if (token !== state.audioGeneration) return;
  if (state.audioUrl) URL.revokeObjectURL(state.audioUrl);
  state.audioUrl = URL.createObjectURL(blob);
  const audio = $("#audio-player");
  audio.src = state.audioUrl;
  audio.hidden = false;
  await audio.play();
}

async function executeAction(action) {
  switch (action.type) {
    case "next":
      await movePage(state.page + 1);
      break;
    case "prev":
      await movePage(state.page - 1);
      break;
    case "page":
      await movePage(action.value);
      if (action.read_after) await readPage();
      break;
    case "chapter_num": {
      const bookmark = state.bookmarks[action.value - 1];
      if (bookmark) {
        await movePage(bookmark.page + 1);
        $("#command-status").textContent = `Chapter ${action.value}: ${bookmark.title}`;
      } else {
        $("#command-status").textContent = `Chapter ${action.value} not found.`;
      }
      break;
    }
    case "next_chapter": {
      const bookmark = state.bookmarks.find((item) => item.page >= state.page);
      if (bookmark) await movePage(bookmark.page + 1);
      break;
    }
    case "prev_chapter": {
      const bookmark = [...state.bookmarks].reverse().find((item) => item.page < state.page - 1);
      if (bookmark) await movePage(bookmark.page + 1);
      break;
    }
    case "chapter_name": {
      const needle = action.text.replace(/chapter/g, "").trim();
      const bookmark = state.bookmarks.find((item) => item.title.toLowerCase().includes(needle));
      if (bookmark) await movePage(bookmark.page + 1);
      else $("#command-status").textContent = "No matching chapter.";
      break;
    }
    case "speed":
      $("#rate").value = Math.min(2, Math.max(0.5, action.value));
      $("#rate-value").textContent = Number($("#rate").value).toFixed(2);
      $("#command-status").textContent = `Reading speed set to ${$("#rate").value}×.`;
      break;
    case "read":
      await readPage();
      break;
    case "unknown": {
      $("#command-status").textContent = "Asking the assistant…";
      const result = await postJson("/api/llm", { prompt: action.text });
      $("#command-status").textContent = result.reply || "(No reply)";
      if (result.reply) await speakText(result.reply);
      break;
    }
    default:
      $("#command-status").textContent = "Command not understood.";
  }
}

async function submitCommand(text) {
  const command = String(text || "").trim();
  if (!command) return;
  $("#command-status").textContent = `Command: ${command}`;
  try {
    const action = await postJson("/api/voice-command", { text: command });
    await executeAction(action);
  } catch (error) {
    $("#command-status").textContent = error.message;
  }
}

function stopRecognition() {
  state.handsFree = false;
  if (state.recognition) {
    try { state.recognition.stop(); } catch (_) { /* already stopped */ }
    state.recognition = null;
  }
  $("#mic-status").textContent = "";
}

function startRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    $("#mic-status").textContent = "Speech recognition is not supported by this browser.";
    $("#hands-free").checked = false;
    return;
  }
  state.handsFree = true;
  const recognition = new SpeechRecognition();
  recognition.continuous = true;
  recognition.interimResults = false;
  recognition.lang = "en-US";
  recognition.onresult = (event) => {
    for (let i = event.resultIndex; i < event.results.length; i += 1) {
      if (event.results[i].isFinal) {
        const transcript = event.results[i][0].transcript.trim();
        $("#mic-status").textContent = `Heard: ${transcript}`;
        submitCommand(transcript).catch((error) => showError(error.message));
      }
    }
  };
  recognition.onerror = (event) => {
    $("#mic-status").textContent = `Microphone error: ${event.error}`;
  };
  recognition.onend = () => {
    if (state.handsFree) {
      try { recognition.start(); } catch (_) { /* wait for click */ }
    }
  };
  state.recognition = recognition;
  try {
    recognition.start();
    $("#mic-status").textContent = "Listening for commands…";
  } catch (error) {
    $("#mic-status").textContent = `Could not start microphone: ${error.message}`;
  }
}

/* ------------------------------------------------------------------- events */
$("#upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  clearError();
  setStatus(`Uploading ${file.name}…`);
  const form = new FormData();
  form.append("file", file);
  try {
    const doc = await api("/api/documents", { method: "POST", body: form });
    state.opened.unshift(doc);
    await openDocument(doc);
    await refreshLibrary();
  } catch (error) {
    showError(error.message);
  } finally {
    event.target.value = "";
  }
});

$("#refresh-library").addEventListener("click", () => refreshLibrary().catch((e) => showError(e.message)));
$("#delete-document").addEventListener("click", async () => {
  if (!state.doc || !window.confirm(`Remove "${state.doc.name}" from the reader?`)) return;
  try {
    await api(`/api/documents/${state.doc.id}`, { method: "DELETE" });
    state.opened = state.opened.filter((doc) => doc.id !== state.doc.id);
    state.doc = null;
    state.pdf = null;
    resetAudio();
    $("#document-title").textContent = "Choose a PDF to begin";
    $("#reader-empty").hidden = false;
    $("#pdf-stage").hidden = true;
    $("#text-view").hidden = true;
    $("#reader-footer").hidden = true;
    $("#delete-document").hidden = true;
    renderOutline();
    renderOpenedList();
    setStatus("Document removed.");
  } catch (error) {
    showError(error.message);
  }
});

$("#previous-page").addEventListener("click", () => movePage(state.page - 1).catch((e) => showError(e.message)));
$("#next-page").addEventListener("click", () => movePage(state.page + 1).catch((e) => showError(e.message)));
$("#page-number").addEventListener("change", () => movePage($("#page-number").value).catch((e) => showError(e.message)));
$("#zoom-in").addEventListener("click", () => {
  state.scale = Math.min(2.5, state.scale + 0.1);
  renderPage().catch((e) => showError(e.message));
});
$("#zoom-out").addEventListener("click", () => {
  state.scale = Math.max(0.6, state.scale - 0.1);
  renderPage().catch((e) => showError(e.message));
});
$("#ocr-page").addEventListener("click", async () => {
  state.useOcr = true;
  try {
    await loadPageText();
    setStatus(`Page ${state.page} re-extracted with OCR.`);
  } catch (error) {
    showError(error.message);
  }
});
$("#toggle-text").addEventListener("click", () => {
  const view = $("#text-view");
  view.hidden = !view.hidden;
  $("#toggle-text").setAttribute("aria-pressed", String(!view.hidden));
});

$("#read-page").addEventListener("click", () => readPage().catch((e) => showError(e.message)));
$("#stop-audio").addEventListener("click", () => {
  $("#audio-player").pause();
  clearHighlight();
});
const audio = $("#audio-player");
audio.addEventListener("loadedmetadata", () => computeTimestamps(audio.duration || 0));
audio.addEventListener("timeupdate", () => highlightWord(audio.currentTime));
audio.addEventListener("ended", clearHighlight);

$("#send-command").addEventListener("click", () => submitCommand($("#command-input").value));
$("#command-input").addEventListener("keydown", (event) => {
  if (event.key === "Enter") submitCommand($("#command-input").value);
});
$("#hands-free").addEventListener("change", (event) => {
  if (event.target.checked) startRecognition();
  else stopRecognition();
});

for (const [inputId, labelId] of [
  ["rate", "rate-value"],
  ["length-scale", "length-scale-value"],
  ["noise-scale", "noise-scale-value"],
  ["noise-w", "noise-w-value"],
]) {
  const input = $(`#${inputId}`);
  const label = $(`#${labelId}`);
  const update = () => { label.textContent = Number(input.value).toFixed(2); };
  input.addEventListener("input", update);
  update();
}

document.querySelectorAll(".tab").forEach((button) => {
  button.addEventListener("click", () => setMode(button.dataset.mode));
});

document.addEventListener("keydown", (event) => {
  if (event.target.matches("input, textarea, select")) return;
  if (event.key === "ArrowRight") movePage(state.page + 1).catch((e) => showError(e.message));
  else if (event.key === "ArrowLeft") movePage(state.page - 1).catch((e) => showError(e.message));
});

window.addEventListener("beforeunload", () => {
  if (state.audioUrl) URL.revokeObjectURL(state.audioUrl);
  stopRecognition();
});

/* -------------------------------------------------------------------- start */
async function refreshHealth() {
  const health = await api("/api/health");
  const status = $("#service-status");
  status.textContent = `Piper TTS: ${health.tts} · OCR: ${health.ocr ? "on" : "off"}`;
  const settings = $("#settings-status");
  settings.replaceChildren();
  for (const [label, value] of [
    ["Piper TTS", health.tts],
    ["OCR", health.ocr ? "available" : "not installed"],
    ["ffmpeg", health.ffmpeg ? "available" : "missing"],
    ["Max upload", `${health.max_upload_mb} MB`],
  ]) {
    const row = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = `${label}: `;
    row.append(strong, document.createTextNode(value));
    settings.append(row);
  }
  if (health.tts === "unreachable") {
    state.voices = {};
    $("#voice-select").replaceChildren(new Option("Piper unavailable", ""));
  } else {
    try {
      state.voices = await api("/api/voices");
      const select = $("#voice-select");
      select.replaceChildren(new Option("Piper default", ""));
      for (const name of Object.keys(state.voices)) select.add(new Option(name, name));
    } catch (error) {
      showError(error.message);
    }
  }
}

initSidePanels();

await Promise.all([
  refreshLibrary().catch((error) => showError(error.message)),
  refreshHealth().catch((error) => showError(error.message)),
]);
