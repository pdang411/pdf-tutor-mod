/* Green AI Assistant GUI — standalone, no framework. */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const els = {
    serviceStatus: $('service-status'),
    provider: $('provider'),
    model: $('model'),
    refreshModels: $('refresh-models'),
    modelStatus: $('model-status'),
    openrouterSettings: $('openrouter-settings'),
    apiKey: $('api-key'),
    keyStatus: $('key-status'),
    ttsEnabled: $('tts-enabled'),
    systemPrompt: $('system-prompt'),
    voice: $('voice'),
    voiceMode: $('voice-mode'),
    voiceStatus: $('voice-status'),
    stopVoice: $('stop-voice'),
    speak: $('speak-command'),
    clearChat: $('clear-chat'),
    chatStatus: $('chat-status'),
    messages: $('messages'),
    chatForm: $('chat-form'),
    chatInput: $('chat-input'),
    send: $('send'),
    hfForm: $('hf-chat-form'),
    hfInput: $('hf_chat_cmd'),
    errorBanner: $('error-banner'),
  };

  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const FALLBACK_VOICES = ['en_GB-alba-medium', 'en_US-lessac-medium', 'en_GB-cori-medium'];

  const state = {
    provider: 'ollama',
    model: '',
    apiKey: '',
    voice: 'en_GB-alba-medium',
    systemPrompt: els.systemPrompt.value,
    ttsEnabled: true,
    voiceMode: false,
    busy: false,
    messages: [],
    defaults: { ollama: 'qwen3.5:latest', openrouter: 'openai/gpt-4o-mini' },
    audioQueue: [],
    audioPlaying: false,
    currentAudio: null,
    audioContext: null,
    rec: null,
    voiceRunning: false,
    speechBuf: '',
    silenceTimer: null,
    recognitionTimer: null,
    lastSpeechText: '',
    pending: [],
  };

  // -------------------------------------------------------------------------
  // Rendering helpers
  // -------------------------------------------------------------------------
  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[char]);
  }

  function renderMarkdown(text) {
    const blocks = [];
    let safe = escapeHtml(text || '');

    safe = safe.replace(/```([\s\S]*?)```/g, (_match, code) => {
      blocks.push('<pre><code>' + code + '</code></pre>');
      return '\u0000' + (blocks.length - 1) + '\u0000';
    });
    safe = safe.replace(/`([^`]+)`/g, '<code>$1</code>');
    safe = safe.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    safe = safe.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    safe = safe.replace(/^###\s+(.*)$/gm, '<h3>$1</h3>');
    safe = safe.replace(/^##\s+(.*)$/gm, '<h2>$1</h2>');
    safe = safe.replace(/^#\s+(.*)$/gm, '<h2>$1</h2>');
    safe = safe.replace(/\n/g, '<br>');
    safe = safe.replace(/\u0000(\d+)\u0000/g, (_match, index) => blocks[Number(index)] || '');
    return safe;
  }

  function emptyState() {
    els.messages.innerHTML =
      '<div class="empty-chat">' +
      '<div class="empty-icon">◆</div>' +
      '<h2>Start a conversation</h2>' +
      '<p>Choose a provider and model on the left, then type or speak a message.</p>' +
      '</div>';
  }

  function appendMessage(role, text) {
    const empty = els.messages.querySelector('.empty-chat');
    if (empty) empty.remove();

    const wrap = document.createElement('div');
    wrap.className = 'msg ' + role;
    const label = document.createElement('div');
    label.className = 'role';
    label.textContent = role === 'user' ? 'You' : 'Assistant';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.innerHTML = renderMarkdown(text);
    wrap.appendChild(label);
    wrap.appendChild(bubble);
    els.messages.appendChild(wrap);
    els.messages.scrollTop = els.messages.scrollHeight;
    return bubble;
  }

  function setStatus(text, isError) {
    els.chatStatus.textContent = text;
    if (isError) {
      els.errorBanner.textContent = text;
      els.errorBanner.hidden = false;
    }
  }

  function clearError() {
    els.errorBanner.hidden = true;
    els.errorBanner.textContent = '';
  }

  function setVoiceStatus(text) {
    els.voiceStatus.textContent = text;
  }

  function apiHeaders() {
    const headers = { 'Content-Type': 'application/json' };
    if (state.provider === 'openrouter' && state.apiKey) {
      headers['X-OpenRouter-Key'] = state.apiKey;
    }
    return headers;
  }

  // -------------------------------------------------------------------------
  // Audio queue (plays full WAV responses sequentially)
  // -------------------------------------------------------------------------
  function getAudioContext() {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) throw new Error('Web Audio is not supported in this browser.');
    if (!state.audioContext) state.audioContext = new Context();
    return state.audioContext;
  }

  function decodeBase64Wav(base64Wav) {
    const binary = atob(base64Wav);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return bytes.buffer;
  }

  function primeAudio() {
    try {
      const context = getAudioContext();
      if (context.state === 'suspended') {
        context.resume()
          .then(() => {
            if (state.audioQueue.length && !state.audioPlaying) void playNextAudio();
          })
          .catch((error) => setVoiceStatus(`Speech playback blocked: ${error.message}`));
      } else if (state.audioQueue.length && !state.audioPlaying) {
        void playNextAudio();
      }
    } catch (error) {
      setVoiceStatus(`Speech playback unavailable: ${error.message}`);
    }
  }

  function enqueueAudio(base64Wav) {
    if (!base64Wav) return;
    state.audioQueue.push(base64Wav);
    if (!state.audioPlaying) void playNextAudio();
  }

  async function playNextAudio() {
    if (state.audioPlaying) return;
    if (!state.audioQueue.length) {
      state.audioPlaying = false;
      state.currentAudio = null;
      return;
    }
    state.audioPlaying = true;
    const base64Wav = state.audioQueue[0];
    let context;
    let buffer;
    try {
      context = getAudioContext();
      if (context.state === 'suspended') await context.resume();
      buffer = await context.decodeAudioData(decodeBase64Wav(base64Wav));
    } catch (error) {
      state.audioPlaying = false;
      if (context && context.state === 'suspended') {
        setVoiceStatus('Click or tap the page to enable speech playback.');
        return;
      }
      state.audioQueue.shift();
      setVoiceStatus(`Speech playback failed: ${error.message}`);
      void playNextAudio();
      return;
    }

    state.audioQueue.shift();
    try {
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      source.onended = () => {
        if (state.currentAudio !== source) return;
        state.currentAudio = null;
        state.audioPlaying = false;
        void playNextAudio();
      };
      state.currentAudio = source;
      source.start(0);
    } catch (error) {
      state.currentAudio = null;
      state.audioPlaying = false;
      setVoiceStatus(`Speech playback failed: ${error.message}`);
      void playNextAudio();
    }
  }

  function stopAudio() {
    state.audioQueue = [];
    const source = state.currentAudio;
    state.currentAudio = null;
    state.audioPlaying = false;
    if (!source) return;
    source.onended = null;
    try { source.stop(); } catch (_) { /* audio may already have ended */ }
  }

  // -------------------------------------------------------------------------
  // Bootstrap: health, models, voices
  // -------------------------------------------------------------------------
  async function loadHealth() {
    try {
      const response = await fetch('/api/health');
      const data = await response.json();
      state.defaults.ollama = data.default_model || state.defaults.ollama;
      state.defaults.openrouter = data.default_openrouter_model || state.defaults.openrouter;
      els.serviceStatus.textContent =
        'TTS ' + (data.tts ? 'ready' : 'offline') + ' · ' +
        (data.openrouter_configured ? 'OpenRouter key active' : 'OpenRouter key optional');
      if (data.openrouter_configured) {
        els.keyStatus.textContent = 'Server key active — leave blank to use it.';
        els.apiKey.placeholder = 'Use server key';
      }
    } catch (error) {
      els.serviceStatus.textContent = 'Services unavailable';
    }
    await Promise.all([loadModels(), loadVoices()]);
  }

  function option(value, label) {
    const el = document.createElement('option');
    el.value = value;
    el.textContent = label || value;
    return el;
  }

  async function loadModels() {
    const provider = state.provider;
    els.modelStatus.textContent = 'Loading models…';
    els.refreshModels.disabled = true;
    try {
      const response = await fetch('/api/models?provider=' + encodeURIComponent(provider), {
        headers: apiHeaders(),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || ('HTTP ' + response.status));
      if (state.provider !== provider) return;

      const models = data.models || [];
      els.model.innerHTML = '';
      if (!models.length) {
        els.model.appendChild(option('', 'No models found'));
      } else {
        models.forEach((name) => els.model.appendChild(option(name, name)));
      }
      const preferred = state.model && state.provider === provider
        ? state.model
        : state.defaults[provider];
      state.model = models.indexOf(preferred) >= 0 ? preferred : (models[0] || preferred || '');
      if (state.model) els.model.value = state.model;
      els.modelStatus.textContent = models.length + ' model' + (models.length === 1 ? '' : 's') + ' available';
    } catch (error) {
      const fallback = state.defaults[provider];
      els.model.innerHTML = '';
      els.model.appendChild(option(fallback, fallback + ' (default)'));
      state.model = fallback;
      els.modelStatus.textContent = 'Using default model — ' + error.message;
    } finally {
      els.refreshModels.disabled = false;
    }
  }

  async function loadVoices() {
    try {
      const response = await fetch('/api/voices');
      const data = await response.json();
      if (!response.ok) throw new Error('HTTP ' + response.status);
      const voices = data.voices || [];
      els.voice.innerHTML = '';
      const choices = voices.length ? voices : FALLBACK_VOICES;
      choices.forEach((name) => els.voice.appendChild(option(name, name)));
      const preferred = voices.indexOf(state.voice) >= 0 ? state.voice : (data.default || choices[0]);
      state.voice = choices.indexOf(preferred) >= 0 ? preferred : choices[0];
      els.voice.value = state.voice;
    } catch (error) {
      els.voice.innerHTML = '';
      FALLBACK_VOICES.forEach((name) => els.voice.appendChild(option(name, name)));
      state.voice = FALLBACK_VOICES[0];
      els.voice.value = state.voice;
    }
  }

  // -------------------------------------------------------------------------
  // Chat streaming
  // -------------------------------------------------------------------------
  function flushPending() {
    if (state.busy || !state.pending.length) return;
    const next = state.pending.shift();
    setTimeout(() => sendMessage(next), 0);
  }

  function sendMessage(rawText) {
    const text = String(rawText || '').trim();
    if (!text) return;
    if (state.busy) {
      state.pending.push(text);
      setStatus('Queued — waiting for current reply');
      return;
    }

    clearError();
    state.busy = true;
    els.send.disabled = true;
    setStatus('Thinking…');

    appendMessage('user', text);
    state.messages.push({ role: 'user', content: text });
    state.messages.push({ role: 'assistant', content: '' });
    const bubble = appendMessage('assistant', '');
    const assistantIndex = state.messages.length - 1;

    const payload = {
      message: text,
      provider: state.provider,
      model: state.model,
      api_key: state.apiKey || null,
      voice: state.voice,
      system_prompt: state.systemPrompt,
      tts_enabled: state.ttsEnabled,
      history: state.messages.slice(0, -2),
    };

    let full = '';

    function handleEvent(event) {
      switch (event.type) {
        case 'delta':
          full += event.text || '';
          bubble.innerHTML = renderMarkdown(full) + '<span class="cursor">▋</span>';
          els.messages.scrollTop = els.messages.scrollHeight;
          break;
        case 'done':
          full = event.text || full;
          bubble.innerHTML = renderMarkdown(full);
          els.messages.scrollTop = els.messages.scrollHeight;
          setStatus('Ready');
          break;
        case 'audio':
          if (event.audio) enqueueAudio(event.audio);
          break;
        case 'warning':
          setStatus(event.message || 'Warning');
          break;
        case 'error':
          throw new Error(event.message || 'Chat failed');
        default:
          break;
      }
    }

    fetch('/api/chat', {
      method: 'POST',
      headers: apiHeaders(),
      body: JSON.stringify(payload),
    })
      .then(async (response) => {
        if (!response.ok) {
          let detail = 'HTTP ' + response.status;
          try {
            const body = await response.json();
            detail = body.detail || detail;
          } catch (_) { /* keep default */ }
          throw new Error(detail);
        }
        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const result = await reader.read();
          if (result.done) break;
          buffer += decoder.decode(result.value, { stream: true });
          let boundary = buffer.indexOf('\n\n');
          while (boundary >= 0) {
            const raw = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 2);
            const line = raw.split('\n').find((part) => part.indexOf('data:') === 0);
            if (line) {
              try {
                handleEvent(JSON.parse(line.slice(5).trim()));
              } catch (parseError) {
                if (parseError instanceof SyntaxError) {
                  // Ignore malformed SSE frames, but keep chat errors visible.
                } else {
                  throw parseError;
                }
              }
            }
            boundary = buffer.indexOf('\n\n');
          }
        }
      })
      .catch((error) => {
        bubble.innerHTML = renderMarkdown(full || ('Error: ' + error.message));
        setStatus('Error', true);
      })
      .finally(() => {
        state.messages[assistantIndex].content = full;
        state.busy = false;
        els.send.disabled = false;
        els.chatInput.focus();
        if (state.voiceRunning) scheduleListening(500);
        flushPending();
      });
  }

  // -------------------------------------------------------------------------
  // Voice input (hidden form bridge, Speak Command, continuous Voice Mode)
  // -------------------------------------------------------------------------
  function submitVoiceText(text) {
    const value = String(text || '').trim();
    if (!value || value === state.lastSpeechText) return;
    state.lastSpeechText = value;
    stopCurrentRecognition();
    state.speechBuf = '';
    clearTimeout(state.silenceTimer);
    sendMessage(value);
  }

  function speechInputReady() {
    if (!window.isSecureContext) {
      setVoiceStatus('Microphone input requires trusted HTTPS. Open https://localhost:8520 and trust its certificate.');
      return false;
    }
    if (!SpeechRecognition) {
      setVoiceStatus('Speech recognition is not supported in this browser.');
      return false;
    }
    return true;
  }

  function speechInputErrorMessage(code) {
    const messages = {
      'not-allowed': 'Chrome blocked microphone access. Allow the microphone for this site in Chrome settings.',
      'service-not-allowed': 'Chrome blocked speech recognition for this site.',
      'audio-capture': 'No microphone was found or it is already in use.',
      network: 'Speech recognition network error. Check the connection and try again.',
      'no-speech': 'No speech detected. Keep speaking or try again.',
    };
    return messages[code] || `Microphone error: ${code || 'unknown'}`;
  }

  function scheduleListening(delay) {
    if (!state.voiceRunning) return;
    clearTimeout(state.recognitionTimer);
    state.recognitionTimer = setTimeout(() => {
      state.recognitionTimer = null;
      startListening();
    }, delay);
  }

  function stopCurrentRecognition() {
    if (!state.rec) return;
    const recognition = state.rec;
    state.rec = null;
    recognition.onend = null;
    recognition.onerror = null;
    recognition.onresult = null;
    try { recognition.stop(); } catch (_) { /* recognition may already have stopped */ }
  }

  function stopVoiceWithStatus(message) {
    stopVoiceMode();
    setVoiceStatus(message);
  }

  function startListening() {
    if (!state.voiceRunning) return;
    if (!speechInputReady()) {
      state.voiceMode = false;
      state.voiceRunning = false;
      els.voiceMode.checked = false;
      return;
    }
    if (state.busy || state.audioPlaying) {
      scheduleListening(500);
      return;
    }
    try {
      state.rec = new SpeechRecognition();
    } catch (error) {
      setVoiceStatus(`Could not start microphone: ${error.message}`);
      scheduleListening(1000);
      return;
    }

    const rec = state.rec;
    rec.continuous = true;
    rec.interimResults = false;
    rec.lang = 'en-US';

    rec.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        if (!event.results[i].isFinal) continue;
        const text = event.results[i][0].transcript.trim();
        if (!text) continue;
        state.speechBuf += (state.speechBuf ? ' ' : '') + text;
        clearTimeout(state.silenceTimer);
        state.silenceTimer = setTimeout(() => {
          const message = state.speechBuf;
          state.speechBuf = '';
          if (message) submitVoiceText(message);
        }, 1500);
      }
    };
    rec.onerror = (event) => {
      if (!state.voiceRunning) return;
      const message = speechInputErrorMessage(event.error);
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed' || event.error === 'audio-capture') {
        stopVoiceWithStatus(message);
        return;
      }
      setVoiceStatus(message);
      scheduleListening(1000);
    };
    rec.onend = () => {
      scheduleListening(500);
    };

    try {
      rec.start();
      setVoiceStatus('Listening…');
    } catch (error) {
      if (error.name === 'NotAllowedError') {
        stopVoiceWithStatus(speechInputErrorMessage('not-allowed'));
      } else {
        setVoiceStatus(`Could not start microphone: ${error.message}`);
        scheduleListening(500);
      }
    }
  }

  function startVoiceMode() {
    if (!speechInputReady()) {
      els.voiceMode.checked = false;
      state.voiceMode = false;
      state.voiceRunning = false;
      return;
    }
    state.voiceMode = true;
    state.voiceRunning = true;
    startListening();
  }

  function stopVoiceMode() {
    state.voiceMode = false;
    state.voiceRunning = false;
    els.voiceMode.checked = false;
    clearTimeout(state.silenceTimer);
    clearTimeout(state.recognitionTimer);
    state.recognitionTimer = null;
    state.speechBuf = '';
    stopCurrentRecognition();
    setVoiceStatus('Voice mode stopped');
  }

  function resetSpeakButton(status) {
    els.speak.disabled = false;
    els.speak.textContent = 'Speak Command';
    if (status) setVoiceStatus(status);
  }

  function speakOnce() {
    if (!speechInputReady()) return;
    if (els.speak.disabled) return;
    els.speak.disabled = true;
    els.speak.textContent = 'Listening…';
    setVoiceStatus('Speak now…');

    let rec;
    try {
      rec = new SpeechRecognition();
    } catch (error) {
      resetSpeakButton('Microphone unavailable');
      return;
    }
    rec.lang = 'en-US';
    rec.continuous = false;
    rec.interimResults = false;

    const timer = setTimeout(() => {
      try { rec.stop(); } catch (_) { /* ignore */ }
      resetSpeakButton('Timed out');
    }, 10000);

    rec.onresult = (event) => {
      clearTimeout(timer);
      const text = event.results[0][0].transcript;
      setVoiceStatus('Done!');
      submitVoiceText(text);
      resetSpeakButton();
    };
    rec.onerror = (event) => {
      clearTimeout(timer);
      resetSpeakButton(speechInputErrorMessage(event.error));
    };
    rec.onend = () => {
      clearTimeout(timer);
      resetSpeakButton();
    };

    try {
      rec.start();
    } catch (error) {
      clearTimeout(timer);
      resetSpeakButton(error.name === 'NotAllowedError'
        ? speechInputErrorMessage('not-allowed')
        : `Could not start microphone: ${error.message}`);
    }
  }

  // -------------------------------------------------------------------------
  // Event wiring
  // -------------------------------------------------------------------------
  els.provider.addEventListener('change', () => {
    state.provider = els.provider.value;
    state.model = '';
    els.openrouterSettings.hidden = state.provider !== 'openrouter';
    loadModels();
  });
  els.model.addEventListener('change', () => { state.model = els.model.value; });
  els.refreshModels.addEventListener('click', loadModels);
  els.apiKey.addEventListener('input', () => { state.apiKey = els.apiKey.value.trim(); });
  els.ttsEnabled.addEventListener('change', () => { state.ttsEnabled = els.ttsEnabled.checked; });
  els.systemPrompt.addEventListener('input', () => { state.systemPrompt = els.systemPrompt.value; });
  els.voice.addEventListener('change', () => { state.voice = els.voice.value; });

  els.voiceMode.addEventListener('change', () => {
    if (els.voiceMode.checked) startVoiceMode();
    else stopVoiceMode();
  });
  els.stopVoice.addEventListener('click', stopVoiceMode);
  els.speak.addEventListener('click', speakOnce);
  document.addEventListener('pointerdown', primeAudio);
  document.addEventListener('keydown', primeAudio);

  els.clearChat.addEventListener('click', () => {
    stopVoiceMode();
    stopAudio();
    state.messages = [];
    state.pending = [];
    emptyState();
    clearError();
    setStatus('Chat cleared');
  });

  els.chatForm.addEventListener('submit', (event) => {
    event.preventDefault();
    const value = els.chatInput.value;
    els.chatInput.value = '';
    sendMessage(value);
  });
  els.chatInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      els.chatForm.requestSubmit();
    }
  });

  els.hfForm.addEventListener('submit', (event) => {
    event.preventDefault();
    submitVoiceText(els.hfInput.value);
    els.hfInput.value = '';
  });

  window.addEventListener('beforeunload', () => {
    stopVoiceMode();
    stopAudio();
    if (state.audioContext) state.audioContext.close();
  });

  setInterval(() => { state.lastSpeechText = ''; }, 10000);
  loadHealth();
})();
