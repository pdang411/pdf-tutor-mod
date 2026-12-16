(() => {
  const $ = (id) => document.getElementById(id);
  const els = {
    serviceStatus: $("service-status"),
    provider: $("provider"),
    model: $("model"),
    refreshModels: $("refresh-models"),
    modelStatus: $("model-status"),
    providerNote: $("provider-note"),
    files: $("pdf-files"),
    template: $("template"),
    subject: $("subject"),
    instructions: $("instructions"),
    introInstructions: $("intro-instructions"),
    dialogInstructions: $("dialog-instructions"),
    voiceA: $("voice-a"),
    voiceB: $("voice-b"),
    voiceStatus: $("voice-status"),
    transcript: $("transcript"),
    feedback: $("feedback"),
    generateDraft: $("generate-draft"),
    regenerateDraft: $("regenerate-draft"),
    generateAudio: $("generate-audio"),
    workStatus: $("work-status"),
    audioPlayer: $("audio-player"),
    downloadAudio: $("download-audio"),
    audioNote: $("audio-note"),
    error: $("error-banner"),
    speedControl: $("speed-control"),
    speedValue: $("speed-value"),
  };
  const state = {
    defaults: { ollama: "", openrouter: "" },
    provider: "ollama",
    model: "",
    speed: 1.0,
  };

  function showError(message) {
    els.error.textContent = message;
    els.error.hidden = false;
  }

  function clearError() {
    els.error.textContent = "";
    els.error.hidden = true;
  }

  async function responseJson(response) {
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || `Request failed (${response.status})`);
    }
    return data;
  }

  async function loadModels() {
    state.provider = els.provider.value;
    els.modelStatus.textContent = "Loading models...";
    els.providerNote.textContent = state.provider === "openrouter"
      ? "OpenRouter uses the OPENROUTER_API_KEY configured for this service."
      : "Models are loaded from the configured Ollama endpoint.";
    els.model.replaceChildren(new Option("Loading models...", ""));
    try {
      const response = await fetch(`/api/models?provider=${encodeURIComponent(state.provider)}`);
      const data = await responseJson(response);
      const models = Array.isArray(data.models) ? data.models : [];
      els.model.replaceChildren();
      if (!models.length) {
        els.model.append(new Option("No models found", ""));
        state.model = "";
        els.modelStatus.textContent = "No models are available for this provider.";
        return;
      }
      models.forEach((name) => els.model.append(new Option(name, name)));
      const preferred = state.defaults[state.provider];
      state.model = models.includes(preferred) ? preferred : models[0];
      els.model.value = state.model;
      els.modelStatus.textContent = `${models.length} model${models.length === 1 ? "" : "s"} available`;
    } catch (error) {
      els.model.replaceChildren(new Option("Could not load models", ""));
      state.model = "";
      els.modelStatus.textContent = error.message;
    }
  }

  function updateSpeedDisplay() {
    els.speedValue.textContent = `${state.speed.toFixed(1)}x`;
  }

  function handleSpeedChange() {
    state.speed = parseFloat(els.speedControl.value);
    updateSpeedDisplay();
  }
    try {
      const response = await fetch("/api/voices");
      const data = await responseJson(response);
      const voices = Array.isArray(data.voices) ? data.voices : [];
      [els.voiceA, els.voiceB].forEach((select) => {
        select.replaceChildren();
        voices.forEach((voice) => select.append(new Option(voice, voice)));
      });
      if (!voices.length) {
        els.voiceStatus.textContent = "No Piper voices are available. Check the Piper service.";
        return;
      }
      els.voiceA.value = voices.includes(data.defaults?.[0]) ? data.defaults[0] : voices[0];
      els.voiceB.value = voices.includes(data.defaults?.[1])
        ? data.defaults[1]
        : (voices[1] || voices[0]);
      els.voiceStatus.textContent = `${voices.length} Piper voice${voices.length === 1 ? "" : "s"} available`;
    } catch (error) {
      els.voiceA.replaceChildren(new Option("Unavailable", ""));
      els.voiceB.replaceChildren(new Option("Unavailable", ""));
      els.voiceStatus.textContent = error.message;
    }
  }

  async function loadHealth() {
    try {
      const response = await fetch("/api/health");
      const data = await responseJson(response);
      state.defaults = data.default_models || state.defaults;
      els.serviceStatus.textContent = data.status === "ok"
        ? "Piper connected"
        : "Service needs attention";
    } catch (error) {
      els.serviceStatus.textContent = "Service status unavailable";
    }
  }

  function setBusy(busy, message) {
    [els.generateDraft, els.regenerateDraft, els.generateAudio].forEach((button) => {
      button.disabled = busy;
    });
    els.workStatus.textContent = message;
  }

  async function draft(regenerate) {
    clearError();
    const files = Array.from(els.files.files || []);
    if (!files.length) {
      showError("Choose at least one PDF first.");
      return;
    }
    if (!state.model) {
      showError("Choose a model. Refresh the model list if it is empty.");
      return;
    }

    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    form.append("provider", state.provider);
    form.append("model", state.model);
    form.append("template", els.template.value);
    form.append("subject", els.subject.value);
    form.append("instructions", els.instructions.value);
    form.append("intro_instructions", els.introInstructions.value);
    form.append("dialog_instructions", els.dialogInstructions.value);
    if (regenerate) {
      form.append("previous_transcript", els.transcript.value);
      form.append("feedback", els.feedback.value);
    }

    setBusy(true, regenerate ? "Revising the draft..." : "Generating the draft...");
    try {
      const response = await fetch("/api/draft", { method: "POST", body: form });
      const data = await responseJson(response);
      els.transcript.value = data.transcript || "";
      els.audioPlayer.hidden = true;
      els.downloadAudio.hidden = true;
      els.audioNote.textContent = "Draft ready. Review it, then create audio with Piper.";
      els.workStatus.textContent = "Draft ready";
    } catch (error) {
      showError(error.message);
      els.workStatus.textContent = "Draft failed";
    } finally {
      setBusy(false, els.workStatus.textContent);
    }
  }

  async function generateAudio() {
    clearError();
    if (!els.transcript.value.trim()) {
      showError("Generate or enter a transcript first.");
      return;
    }
    if (!els.voiceA.value || !els.voiceB.value) {
      showError("Choose two available Piper voices.");
      return;
    }
    setBusy(true, "Generating audio with Piper...");
    try {
      const response = await fetch("/api/audio", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          transcript: els.transcript.value,
          voice_a: els.voiceA.value,
          voice_b: els.voiceB.value,
          speed: state.speed,
        }),
      });
      const data = await responseJson(response);
      const url = `${data.audio_url}?v=${Date.now()}`;
      els.audioPlayer.src = url;
      els.audioPlayer.hidden = false;
      els.downloadAudio.href = data.audio_url;
      els.downloadAudio.download = `podcast-${data.audio_id}.mp3`;
      els.downloadAudio.hidden = false;
      els.audioNote.textContent = "Podcast audio is ready.";
      els.workStatus.textContent = "Audio ready";
    } catch (error) {
      showError(error.message);
      els.workStatus.textContent = "Audio generation failed";
    } finally {
      setBusy(false, els.workStatus.textContent);
    }
  }

  els.provider.addEventListener("change", loadModels);
  els.model.addEventListener("change", () => { state.model = els.model.value; });
  els.refreshModels.addEventListener("click", loadModels);
  els.speedControl.addEventListener("input", handleSpeedChange);
  els.generateDraft.addEventListener("click", () => draft(false));
  els.regenerateDraft.addEventListener("click", () => draft(true));
  els.generateAudio.addEventListener("click", generateAudio);

  loadHealth();
  loadModels();
  loadVoices();
  
  // Initialize speed control
  updateSpeedDisplay();
})();
