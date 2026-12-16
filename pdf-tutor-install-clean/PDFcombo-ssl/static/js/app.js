import { formData, json, request } from "./api.js";
import { Flashcards } from "./flashcards.js";
import { PdfReader } from "./reader.js";

const $ = selector => document.querySelector(selector);
const cards = new Flashcards();
let activeDocument = null;
let selectionText = "";
let selectionPage = null;
let tutorSession = null;
let lastAnswer = "";

function showError(message) {
  const banner = $("#global-error");
  banner.textContent = message;
  banner.hidden = false;
}

function clearError() {
  $("#global-error").hidden = true;
}

function isDeckMissing(error) {
  return /deck not found/i.test(error?.message || "");
}

function deckMissingMessage() {
  return "That deck was deleted. Generate a new deck or choose another deck.";
}

function setMode(mode) {
  document.querySelectorAll(".tab").forEach(button => {
    button.classList.toggle("active", button.dataset.mode === mode);
  });
  document.querySelectorAll(".mode-panel").forEach(panel => {
    panel.hidden = panel.id !== `panel-${mode}`;
  });
}

/* ------------------------------------------- side panel collapse / slide */
const SIDE_PANELS = {
  left: { shell: ".library-panel", toggle: "#toggle-library", rail: "#rail-library", min: 150, max: 520, fallback: 220 },
  right: { shell: ".study-panel", toggle: "#toggle-study", rail: "#rail-study", min: 220, max: 620, fallback: 360 },
};

function sideWidth(side) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(`--${side}-expanded-w`).trim();
  return parseFloat(value) || SIDE_PANELS[side].fallback;
}

function setSideWidth(side, width) {
  const rule = SIDE_PANELS[side];
  const px = Math.round(Math.min(rule.max, Math.max(rule.min, width)));
  document.documentElement.style.setProperty(`--${side}-expanded-w`, `${px}px`);
  try { localStorage.setItem(`pdfStudyDesk.${side}Width`, String(px)); } catch (_) { /* storage unavailable */ }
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
  try { localStorage.setItem(`pdfStudyDesk.${side}Collapsed`, collapsed ? "1" : "0"); } catch (_) { /* storage unavailable */ }
}

function initSidePanels() {
  for (const side of ["left", "right"]) {
    const rule = SIDE_PANELS[side];
    const toggle = $(rule.toggle);
    const rail = $(rule.rail);

    try {
      const savedWidth = Number(localStorage.getItem(`pdfStudyDesk.${side}Width`));
      if (savedWidth) setSideWidth(side, savedWidth);
      if (localStorage.getItem(`pdfStudyDesk.${side}Collapsed`) === "1") {
        setPanelCollapsed(side, true);
      }
    } catch (_) { /* storage unavailable */ }

    let startX = 0;
    let startWidth = 0;
    let dragging = false;
    let moved = false;

    toggle.addEventListener("pointerdown", event => {
      if (event.button !== 0) return;
      startX = event.clientX;
      startWidth = sideWidth(side);
      dragging = true;
      moved = false;
      document.body.classList.add("resizing");
      try { toggle.setPointerCapture(event.pointerId); } catch (_) { /* no active pointer */ }
    });
    toggle.addEventListener("pointermove", event => {
      if (!dragging) return;
      const delta = event.clientX - startX;
      if (!moved && Math.abs(delta) < 4) return;
      moved = true;
      setSideWidth(side, startWidth + (side === "left" ? delta : -delta));
    });
    const stopDrag = event => {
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

const reader = new PdfReader((text, page) => {
  selectionText = text;
  selectionPage = page;
  $("#selection-state").textContent = text
    ? `Selected ${text.length} characters from page ${page || "unknown"}.`
    : "Select text to make grounded cards or ask the tutor.";
});

async function loadLibrary() {
  const documents = await json("/api/documents");
  const list = $("#library-list");
  list.replaceChildren();
  if (!documents.length) {
    const empty = document.createElement("p");
    empty.className = "muted";
    empty.textContent = "Your documents will appear here.";
    list.append(empty);
    return;
  }
  for (const item of documents) {
    const button = document.createElement("button");
    button.className = `library-item${item.id === activeDocument?.id ? " selected" : ""}`;
    const name = document.createElement("strong");
    name.textContent = item.original_name;
    const meta = document.createElement("small");
    meta.textContent = `${item.page_count} pages · ${(item.file_size / 1048576).toFixed(1)} MB`;
    button.append(name, meta);
    button.addEventListener("click", () => openDocument(item.id));
    list.append(button);
  }
}

async function openDocument(id) {
  clearError();
  selectionText = "";
  selectionPage = null;
  $("#selection-state").textContent = "Select text to make grounded cards or ask the tutor.";
  activeDocument = await json(`/api/documents/${id}`);
  tutorSession = null;
  $("#document-title").textContent = activeDocument.original_name;
  $("#reader-empty").hidden = true;
  $("#pdf-stage").hidden = false;
  $("#reader-footer").hidden = false;
  $("#delete-document").hidden = false;
  $("#page-total").textContent = `/ ${activeDocument.page_count}`;
  $("#page-number").max = activeDocument.page_count;
  $("#page-number").value = 1;
  $("#range-start").max = activeDocument.page_count;
  $("#range-end").max = activeDocument.page_count;
  $("#range-end").value = activeDocument.page_count;
  const outline = $("#outline-select");
  outline.replaceChildren();
  for (const item of activeDocument.toc) {
    if (!item.page) continue;
    const option = new Option(`${"— ".repeat(Math.max(0, item.level - 1))}${item.title}`, item.page);
    outline.add(option);
  }
  outline.hidden = outline.options.length === 0;
  await reader.open(id);
  await loadLibrary();
}

async function renderPage() {
  await reader.goTo($("#page-number").value);
  $("#page-number").value = reader.currentPage;
}

async function movePage(page) {
  await reader.goTo(page);
  $("#page-number").value = reader.currentPage;
}

async function generateCards(source) {
  if (!activeDocument) throw new Error("Choose a PDF first.");
  // A tab can keep a deck ID after that deck was deleted or the stack reinstalled.
  await cards.ensureValidDeck();
  const body = {
    document_id: activeDocument.id,
    deck_id: cards.deckId || undefined,
    count: Number($("#card-count").value),
    difficulty: $("#card-difficulty").value,
    title: `${activeDocument.original_name} cards`,
    provider: $("#llm-provider").value,
  };
  if (body.provider === "openrouter") {
    body.model = $("#openrouter-model").value;
    if (!body.model) throw new Error("Select an OpenRouter model first.");
  } else {
    const model = $("#ollama-model").value;
    if (model) body.model = model;
  }
  if (source === "selection") {
    if (!selectionText) throw new Error("Select text in the PDF first.");
    body.selected_text = selectionText;
    body.page_start = selectionPage || undefined;
  } else {
    body.page_start = source === "whole" ? 1 :
      source === "range" ? Number($("#range-start").value) : reader.currentPage;
    body.page_end = source === "whole" ? activeDocument.page_count :
      source === "range" ? Number($("#range-end").value) : reader.currentPage;
  }
  const result = await json("/api/flashcards/generate", {
    method: "POST", body: JSON.stringify(body),
  });
  await cards.open(result.deck_id);
  await loadLibrary();
  $("#generation-message").textContent = `Saved ${result.cards.length} cards to your deck.`;
}

async function askTutor() {
  if (!activeDocument) throw new Error("Choose a PDF first.");
  const question = $("#tutor-question").value.trim();
  if (!question) throw new Error("Enter a question.");
  $("#ask-tutor").disabled = true;
  $("#tutor-answer").textContent = "Thinking…";
  try {
    const response = await json("/api/tutor/chat", {
      method: "POST",
      body: JSON.stringify({
        document_id: activeDocument.id,
        question,
        session_id: tutorSession || undefined,
        ...(selectionPage
          ? { page_start: selectionPage, page_end: selectionPage }
          : {}),
        selected_text: selectionText || undefined,
      }),
    });
    tutorSession = response.session_id;
    lastAnswer = response.answer;
    const answer = $("#tutor-answer");
    answer.replaceChildren();
    const paragraph = document.createElement("p");
    paragraph.textContent = response.answer;
    answer.append(paragraph);
    for (const page of response.source_pages) {
      const jump = document.createElement("button");
      jump.className = "page-reference";
      jump.textContent = `Page ${page}`;
      jump.addEventListener("click", async () => {
        await reader.goTo(page);
        $("#page-number").value = page;
      });
      answer.append(jump);
    }
    $("#speak-answer").disabled = false;
  } finally {
    $("#ask-tutor").disabled = false;
  }
}

async function refreshHealth() {
  try {
    const status = await json("/api/health");
    const summary = `Ollama ${status.ollama.status} · Piper ${status.piper.status} · OpenRouter ${status.openrouter.status}`;
    $("#service-status").textContent = summary;
    const settings = $("#settings-status");
    settings.replaceChildren();
    for (const [label, value] of [
      ["Ollama", status.ollama.status],
      ["Configured model", status.ollama.model],
      ["Model available", status.ollama.model_configured ? "yes" : "no"],
      ["Piper", status.piper.status],
      ["OpenRouter", status.openrouter.error || status.openrouter.status],
      ["OCR", status.ocr_enabled ? "enabled" : "disabled"],
    ]) {
      const line = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = `${label}: `;
      line.append(name, document.createTextNode(value));
      settings.append(line);
    }
    if (status.piper.status === "unreachable") {
      $("#voice-select").replaceChildren(new Option("Piper unavailable", ""));
    } else {
      try {
        await loadVoices();
      } catch (error) {
        $("#voice-select").replaceChildren(
          new Option(`Piper unavailable: ${error.message}`, ""),
        );
      }
    }
  } catch (error) {
    $("#service-status").textContent = "Service status unavailable";
    showError(error.message);
  }
}

async function loadOllamaModels() {
  const select = $("#ollama-model");
  const status = $("#ollama-model-status");
  const previous = select.value;
  select.disabled = true;
  $("#refresh-ollama-models").disabled = true;
  status.textContent = "Loading installed Ollama models…";
  try {
    const models = await json("/api/ollama/models");
    select.replaceChildren(new Option("Default from server", ""));
    for (const model of models) select.add(new Option(model, model));
    if (models.includes(previous)) select.value = previous;
    status.textContent = `${models.length} Ollama model${models.length === 1 ? "" : "s"} available.`;
  } catch (error) {
    select.replaceChildren(new Option("Default from server", ""));
    status.textContent = error.message;
  } finally {
    select.disabled = false;
    $("#refresh-ollama-models").disabled = false;
  }
}

async function loadOpenRouterModels() {
  const select = $("#openrouter-model");
  const status = $("#openrouter-model-status");
  const previous = select.value;
  select.disabled = true;
  $("#refresh-openrouter-models").disabled = true;
  status.textContent = "Loading OpenRouter models…";
  try {
    const models = await json("/api/openrouter/models");
    select.replaceChildren(new Option("Select a model", ""));
    for (const model of models) {
      const prices = model.prompt_per_million !== null && model.completion_per_million !== null
        ? ` — $${model.prompt_per_million} / $${model.completion_per_million} per 1M tokens`
        : " — pricing unavailable";
      select.add(new Option(`${model.id}${prices}`, model.id));
    }
    if (models.some(model => model.id === previous)) select.value = previous;
    status.textContent = `${models.length} models available, lowest combined token price first.`;
  } catch (error) {
    select.replaceChildren(new Option("Select a model", ""));
    status.textContent = error.message;
  } finally {
    select.disabled = false;
    $("#refresh-openrouter-models").disabled = false;
  }
}

async function loadVoices() {
  const voices = await json("/api/voice/voices");
  const select = $("#voice-select");
  select.replaceChildren();
  const names = Object.keys(voices);
  if (!names.length) select.add(new Option("Piper default voice", ""));
  for (const name of names) select.add(new Option(name, name));
}

async function synthesize(text) {
  const response = await request("/api/voice/synthesize", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, voice: $("#voice-select").value || null }),
  });
  const audio = new Audio(URL.createObjectURL(await response.blob()));
  await audio.play();
}

$("#upload").addEventListener("change", async event => {
  const file = event.target.files[0];
  if (!file) return;
  clearError();
  $("#service-status").textContent = "Uploading and extracting PDF text…";
  try {
    const data = new FormData();
    data.append("file", file);
    const document = await formData("/api/documents", data);
    await openDocument(document.id);
  } catch (error) {
    showError(error.message);
  } finally {
    event.target.value = "";
    await refreshHealth();
  }
});

$("#refresh-library").addEventListener("click", () => loadLibrary().catch(error => showError(error.message)));
$("#refresh-decks").addEventListener("click", () => cards.refreshDecks().catch(error => showError(error.message)));
$("#delete-document").addEventListener("click", async () => {
  if (!activeDocument || !window.confirm(`Delete "${activeDocument.original_name}"?`)) return;
  try {
    let response = await fetch(`/api/documents/${activeDocument.id}`, { method: "DELETE" });
    if (response.status === 409 && window.confirm("This document has saved decks. Delete those decks and their review history too?")) {
      response = await fetch(`/api/documents/${activeDocument.id}?delete_decks=true`, { method: "DELETE" });
    }
    if (!response.ok) {
      const error = await response.json();
      throw new Error(error.detail || "Could not delete the document.");
    }
    activeDocument = null;
    tutorSession = null;
    $("#document-title").textContent = "Choose a PDF to begin";
    $("#delete-document").hidden = true;
    $("#reader-empty").hidden = false;
    $("#pdf-stage").hidden = true;
    $("#reader-footer").hidden = true;
    $("#page-total").textContent = "/ 0";
    await cards.clearSelection();
    await loadLibrary();
    await cards.refreshDecks();
  } catch (error) {
    showError(error.message);
  }
});
$("#previous-page").addEventListener("click", () => { movePage(reader.currentPage - 1).catch(error => showError(error.message)); });
$("#next-page").addEventListener("click", () => { movePage(reader.currentPage + 1).catch(error => showError(error.message)); });
$("#page-number").addEventListener("change", () => renderPage().catch(error => showError(error.message)));
$("#outline-select").addEventListener("change", event => {
  movePage(event.target.value).catch(error => showError(error.message));
});
$("#zoom-in").addEventListener("click", () => { reader.scale = Math.min(2.5, reader.scale + 0.1); reader.render().catch(error => showError(error.message)); });
$("#zoom-out").addEventListener("click", () => { reader.scale = Math.max(0.6, reader.scale - 0.1); reader.render().catch(error => showError(error.message)); });
$("#generation-scope").addEventListener("change", event => {
  $("#range-fields").hidden = event.target.value !== "range";
});
$("#llm-provider").addEventListener("change", () => {
  const openrouter = $("#llm-provider").value === "openrouter";
  $("#ollama-options").hidden = openrouter;
  $("#openrouter-options").hidden = !openrouter;
  if (openrouter) {
    if ($("#openrouter-model").options.length === 1) loadOpenRouterModels();
  } else if ($("#ollama-model").options.length === 1) {
    loadOllamaModels();
  }
});
$("#refresh-ollama-models").addEventListener("click", loadOllamaModels);
$("#refresh-openrouter-models").addEventListener("click", loadOpenRouterModels);
$("#generate-cards").addEventListener("click", async () => {
  $("#generate-cards").disabled = true;
  $("#generation-message").textContent = "Generating…";
  try {
    await generateCards($("#generation-scope").value);
  } catch (error) {
    $("#generation-message").textContent = isDeckMissing(error) ? deckMissingMessage() : error.message;
  } finally {
    $("#generate-cards").disabled = false;
  }
});
$("#make-selection-cards").addEventListener("click", async () => {
  setMode("flashcards");
  try {
    await generateCards("selection");
  } catch (error) {
    showError(isDeckMissing(error) ? deckMissingMessage() : error.message);
  }
});
$("#new-card").addEventListener("click", async () => {
  try {
    await cards.ensureValidDeck();
    if (!cards.deckId) {
      const title = activeDocument ? `${activeDocument.original_name} cards` : "My cards";
      const deck = await json("/api/decks", {
        method: "POST", body: JSON.stringify({ title, document_id: activeDocument?.id || null }),
      });
      cards.deckId = deck.id;
    }
    const front = window.prompt("Question");
    if (!front?.trim()) return;
    const back = window.prompt("Answer");
    if (!back?.trim()) return;
    await json(`/api/decks/${cards.deckId}/cards`, {
      method: "POST", body: JSON.stringify({ front: front.trim(), back: back.trim() }),
    });
    await cards.open(cards.deckId);
  } catch (error) {
    showError(isDeckMissing(error) ? deckMissingMessage() : error.message);
  }
});
$("#export-deck").addEventListener("click", async () => {
  try {
    await cards.ensureValidDeck();
    if (!cards.deckId) {
      showError("Choose a deck first.");
      return;
    }
    if (!window.confirm("Approve and export this deck for the quiz?")) return;
    const result = await json(`/api/decks/${cards.deckId}/export`, { method: "POST" });
    $("#export-status").textContent = `Exported deck ${result.deck_id} (${result.exported_at}).`;
  } catch (error) {
    showError(isDeckMissing(error) ? deckMissingMessage() : error.message);
  }
});
$("#review-deck").addEventListener("change", event => {
  if (event.target.value) cards.open(event.target.value).catch(error => showError(error.message));
});
$("#delete-deck").addEventListener("click", async () => {
  try {
    const valid = await cards.ensureValidDeck();
    if (!valid) {
      showError(deckMissingMessage());
      await cards.refreshDecks();
      return;
    }
    if (!window.confirm("Delete this deck and its cards and review history?")) return;
    await json(`/api/decks/${cards.deckId}`, { method: "DELETE" });
    await cards.clearSelection();
    await cards.refreshDecks();
  } catch (error) {
    showError(isDeckMissing(error) ? deckMissingMessage() : error.message);
  }
});
$("#review-card").addEventListener("click", () => cards.reveal());
$("#review-prev").addEventListener("click", () => cards.move(-1));
$("#review-next").addEventListener("click", () => cards.move(1));
$("#review-shuffle").addEventListener("click", () => cards.shuffle());
$("#mark-again").addEventListener("click", () => cards.rate("again").catch(error => showError(error.message)));
$("#mark-known").addEventListener("click", () => cards.rate("known").catch(error => showError(error.message)));
$("#speak-card").addEventListener("click", () => {
  const card = cards.cards[cards.index];
  if (card) synthesize(`${card.front}. ${card.back}`).catch(error => showError(error.message));
});
$("#listen-answer").addEventListener("click", () => {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const card = cards.cards[cards.index];
  if (!SpeechRecognition) {
    $("#voice-answer-status").textContent = "Speech recognition is not supported by this browser.";
    return;
  }
  if (!card) {
    $("#voice-answer-status").textContent = "Choose a deck with cards first.";
    return;
  }
  const recognition = new SpeechRecognition();
  recognition.continuous = false;
  recognition.interimResults = false;
  recognition.lang = navigator.language || "en-US";
  $("#voice-answer-status").textContent = "Listening…";
  recognition.onerror = event => {
    $("#voice-answer-status").textContent = `Speech recognition failed: ${event.error}`;
  };
  recognition.onresult = async event => {
    const responseText = event.results[0][0].transcript.trim();
    try {
      const command = await json("/api/tutor/voice-command", {
        method: "POST", body: JSON.stringify({ text: responseText }),
      });
      if (command.action === "next") {
        $("#voice-answer-status").textContent = "Moving to the next card.";
        cards.move(1);
        return;
      }
      const grade = await json("/api/tutor/grade", {
        method: "POST",
        body: JSON.stringify({ answer: responseText, correct_answer: card.back }),
      });
      const rating = grade.correct ? "known" : "again";
      $("#voice-answer-status").textContent = grade.correct
        ? `Correct: ${responseText}`
        : `Needs review: ${card.back}`;
      await cards.rate(rating, responseText);
    } catch (error) {
      $("#voice-answer-status").textContent = error.message;
    }
  };
  try {
    recognition.start();
  } catch (error) {
    $("#voice-answer-status").textContent = `Could not start speech recognition: ${error.message}`;
  }
});
$("#ask-tutor").addEventListener("click", () => askTutor().catch(error => {
  $("#tutor-answer").textContent = error.message;
}));
$("#speak-answer").addEventListener("click", () => synthesize(lastAnswer).catch(error => showError(error.message)));
$("#test-voice").addEventListener("click", () => synthesize($("#voice-test").value).catch(error => showError(error.message)));
$("#run-ocr").addEventListener("click", async () => {
  if (!activeDocument) return showError("Choose a PDF first.");
  try {
    const result = await json(
      `/api/documents/${activeDocument.id}/extract?page=${reader.currentPage}`,
      { method: "POST" },
    );
    $("#selection-state").textContent =
      `Page ${reader.currentPage} text (${result.extraction_method}) saved (${result.extracted_text.length} characters).`;
  } catch (error) {
    showError(error.message);
  }
});
$("#legacy-import").addEventListener("change", async event => {
  const file = event.target.files[0];
  if (!file) return;
  const data = new FormData();
  data.append("file", file);
  try {
    const ocr = $("#legacy-ocr").checked ? "?enable_ocr=true" : "";
    const result = await formData(`/api/legacy/qa${ocr}`, data);
    await cards.refreshDecks();
    await cards.open(result.deck_id);
    setMode("flashcards");
    $("#generation-message").textContent = `Imported ${result.imported_cards} Q&A cards.`;
  } catch (error) { showError(error.message); }
  event.target.value = "";
});
document.querySelectorAll(".tab").forEach(button => button.addEventListener("click", () => setMode(button.dataset.mode)));
document.addEventListener("keydown", event => {
  if (event.target.matches("input, textarea, select")) return;
  if (event.code === "Space" || event.code === "Enter") {
    if (!$("#panel-review").hidden) { event.preventDefault(); cards.reveal(); }
  } else if (event.key === "ArrowRight" && !$("#panel-review").hidden) {
    cards.move(1);
  } else if (event.key === "ArrowLeft" && !$("#panel-review").hidden) {
    cards.move(-1);
  }
});

initSidePanels();

await Promise.all([
  loadLibrary().catch(error => showError(error.message)),
  cards.refreshDecks().catch(error => showError(error.message)),
  refreshHealth(),
  loadOllamaModels().catch(error => showError(error.message)),
]);
