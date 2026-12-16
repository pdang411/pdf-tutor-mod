# --- Imports ---
import base64
import os
import re
import requests
import streamlit as st
from openai import OpenAI
from pipertalk.tts_utils import clean_text_for_tts

# --- Streamlit Page Config ---
st.set_page_config(layout="wide")

# --- Configuration ---
LLM_URL = os.environ.get("LLM_URL", "http://192.168.1.16:11434/v1")
TTS_BASE_URL = os.environ.get("TTS_BASE_URL", "http://localhost:5000")
TTS_WS_URL = os.environ.get("TTS_WS_URL", "ws://localhost:5000/ws/voice")

# --- LLM Client Initialization ---
llm_client = OpenAI(base_url=LLM_URL, api_key="not-needed", timeout=60)

_tts_session = requests.Session()
_tts_adapter = requests.adapters.HTTPAdapter(
    pool_connections=1,
    pool_maxsize=4,
    max_retries=1,
)
_tts_session.mount("http://", _tts_adapter)
_tts_session.mount("https://", _tts_adapter)

# --- Browser Audio Queue ---
_AUDIO_QUEUE_INITED = False


def _init_audio_queue():
    """Injects Web Audio API audio queue into the browser page via st.html().
    Creates a global audio context, decodes base64 WAV, and plays sequentially.
    Primes AudioContext on first user gesture (click, touch, keydown).
    Safe to call multiple times — runs only once."""
    global _AUDIO_QUEUE_INITED
    if _AUDIO_QUEUE_INITED:
        return
    _AUDIO_QUEUE_INITED = True
    st.html(
        """
<script>
(function() {
    if (window.__ttsInited) return;
    window.__ttsInited = true;
    var w = window.parent || window;
    w._audioQueue = [];
    w._isPlaying = false;
    w._audioCtx = null;

    w._getAudioCtx = function() {
        if (!w._audioCtx) {
            w._audioCtx = new (window.AudioContext || window.webkitAudioContext)();
        }
        return w._audioCtx;
    };

    w._base64ToBuffer = function(b64) {
        var binary = atob(b64);
        var bytes = new Uint8Array(binary.length);
        for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
        return bytes.buffer;
    };

    w._playNext = function() {
        if (w._audioQueue.length === 0) { w._isPlaying = false; return; }
        w._isPlaying = true;
        var data = w._audioQueue.shift();
        var ctx = w._getAudioCtx();
        var play = function() {
            try {
                ctx.decodeAudioData(w._base64ToBuffer(data)).then(function(buffer) {
                    var source = ctx.createBufferSource();
                    source.buffer = buffer;
                    source.connect(ctx.destination);
                    source.onended = function() { w._playNext(); };
                    source.start(0);
                }).catch(function() {
                    w._playNext();
                });
            } catch(e) {
                w._playNext();
            }
        };
        if (ctx.state === 'suspended') {
            ctx.resume().then(play).catch(play);
        } else {
            play();
        }
    };

    w.enqueueAudio = function(b64) {
        w._audioQueue.push(b64);
        if (!w._isPlaying) w._playNext();
    };

    var prime = function() {
        var ctx = w._getAudioCtx();
        if (ctx.state === 'suspended') ctx.resume();
    };
    document.addEventListener('click', prime, {once: true});
    document.addEventListener('touchstart', prime, {once: true});
    document.addEventListener('keydown', prime, {once: true});
})();
</script>
""",
        unsafe_allow_javascript=True,
    )


# --- Audio Enqueue Helper ---
def _enqueue_audio(wav_bytes: bytes):
    """Sends raw WAV bytes to the browser's JS audio queue as base64.
    The queue decodes and plays each segment sequentially via Web Audio API."""
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    st.html(
        f"<script>(window.parent||window).enqueueAudio('{b64}');</script>",
        unsafe_allow_javascript=True,
    )


# --- LLM / Voice Utilities ---
def get_local_models():
    """Fetches available LLM models from the OpenAI-compatible API endpoint.
    Returns list of model IDs (strings) or an error message string."""
    try:
        models = llm_client.models.list().data
        return [m.id for m in models if hasattr(m, "id")]
    except Exception as e:
        return [f"Error loading models: {e}"]


def get_piper_voices():
    """Queries the Piper TTS server for available voice names.
    Tries /voices then /voices.json endpoints, returns list of voice IDs.
    Returns empty list on failure."""
    for ep in ["/voices", "/voices.json"]:
        try:
            resp = _tts_session.get(f"{TTS_BASE_URL}{ep}", timeout=10)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict):
                return list(data.keys())
            if isinstance(data, list):
                return data
        except Exception:
            continue
    return []


# --- TTS Synthesis ---
def synthesize(text, voice):
    """Sends cleaned text + voice ID to Piper TTS /synthesize endpoint.
    Returns WAV bytes on success, empty bytes on error."""
    payload = {"text": text, "voice": voice, "response_format": "wav"}
    try:
        resp = _tts_session.post(
            f"{TTS_BASE_URL}/synthesize",
            json=payload,
            timeout=120,
        )
        resp.raise_for_status()
        return resp.content
    except Exception as e:
        st.error(f"TTS error: {e}")
        return b""


# --- Synchronized LLM + TTS Streaming ---
def synced_stream(prompt, model="qwen3.5:latest", voice="en_GB-alba-medium"):
    """Generator: streams LLM response tokens while building full response.
    Accepts system prompt from session_state, last 10 messages as context.
    Yields each token; caller accumulates for TTS + display.
    Returns full response text after exhaustion."""
    full_text = ""

    try:
        messages = [
            {"role": "system", "content": st.session_state.get("system_prompt", "You are a helpful assistant.")},
        ]
        history = st.session_state.get("messages", [])[-10:]
        for m in history:
            messages.append({"role": m["role"], "content": m["content"]})
        messages.append({"role": "user", "content": prompt})

        stream = llm_client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.7,
            stream=True,
        )
        for chunk in stream:
            delta = chunk.choices[0].delta.content
            if not delta:
                continue
            full_text += delta
            yield delta
    except Exception as e:
        yield f"Error: {e}"

    return full_text


# --- Chat Input Handler ---
def _speak_text(text, voice):
    """Cleans markdown from text, synthesizes via TTS, and queues audio in browser.
    Respects tts_enabled session_state flag."""
    tts_text = clean_text_for_tts(text)
    if tts_text and st.session_state.get("tts_enabled", True):
        audio = synthesize(tts_text, voice)
        if audio:
            _enqueue_audio(audio)

def handle_input(user_text, model, voice):
    """Processes user message: appends to chat history, streams LLM response,
    appends assistant reply, then triggers TTS for the full response."""
    st.session_state.messages.append({"role": "user", "content": user_text})
    with st.chat_message("user"):
        st.markdown(user_text)
    with st.chat_message("assistant"):
        full_response = st.write_stream(synced_stream(user_text, model, voice))
    st.session_state.messages.append({"role": "assistant", "content": full_response})
    if full_response.strip():
        _speak_text(full_response, voice)


# --- Voice Panel HTML ---
def _voice_panel_html(ws_url: str, llm_model: str = "", tts_voice: str = "") -> str:
    """Returns HTML/CSS/JS for the voice mode chat panel embed.
    Manages WebSocket, speech recognition, PCM audio playback,
    conversation display, and auto-reconnect."""
    return f"""\
<div id="vp-root">
  <div id="vp-topbar">
    <span id="vp-orb" class="idle"></span>
    <span id="vp-label">Idle</span>
    <span id="vp-count" style="font-size:11px;color:#666;"></span>
    <span style="flex:1"></span>
    <button id="vp-stop">Stop Voice Mode</button>
  </div>
  <div id="vp-chat" style="flex:1;overflow-y:auto;padding:8px 12px;font-size:14px;"></div>
  <div id="vp-input-row">
    <input id="vp-textin" type="text" placeholder="Type a message..." />
    <button id="vp-sendbtn">Send</button>
  </div>
</div>
<style>
  #vp-root {{ display:flex; flex-direction:column; border:1px solid #333; border-radius:10px; background:#1a1a2e; color:#eee; height:380px; margin:8px 0; font-family:-apple-system,sans-serif; }}
  #vp-topbar {{ display:flex; align-items:center; gap:10px; padding:10px 14px; border-bottom:1px solid #333; background:#16162a; border-radius:10px 10px 0 0; }}
  #vp-orb {{ width:14px; height:14px; border-radius:50%; flex-shrink:0; transition:all .25s; }}
  #vp-orb.idle {{ background:#555; }}
  #vp-orb.listening {{ background:#22c55e; box-shadow:0 0 12px #22c55e88; }}
  #vp-orb.thinking {{ background:#f59e0b; box-shadow:0 0 12px #f59e0b88; animation:vp-pulse 1s infinite; }}
  #vp-orb.speaking {{ background:#3b82f6; box-shadow:0 0 16px #3b82f688; animation:vp-pulse .5s infinite; }}
  @keyframes vp-pulse {{ 0%,100% {{ transform:scale(1); }} 50% {{ transform:scale(1.2); }} }}
  #vp-label {{ font-size:13px; color:#999; }}
  #vp-stop {{ padding:5px 14px; border:none; border-radius:14px; background:#dc2626; color:#fff; font-size:12px; cursor:pointer; }}
  #vp-stop:hover {{ background:#b91c1c; }}
  #vp-chat {{ scrollbar-width:thin; }}
  #vp-chat .vm {{ padding:6px 10px; margin:4px 0; border-radius:8px; max-width:88%; line-height:1.4; word-wrap:break-word; }}
  #vp-chat .vm.user {{ background:#1e3a5f; align-self:flex-end; margin-left:auto; }}
  #vp-chat .vm.asst {{ background:#2a2a3e; align-self:flex-start; }}
  #vp-input-row {{ display:flex; gap:6px; padding:8px 12px; border-top:1px solid #333; }}
  #vp-textin {{ flex:1; padding:8px 12px; border-radius:16px; border:1px solid #444; background:#222; color:#eee; font-size:13px; outline:none; }}
  #vp-textin:focus {{ border-color:#3b82f6; }}
  #vp-sendbtn {{ padding:6px 16px; border:none; border-radius:16px; background:#3b82f6; color:#fff; font-size:13px; cursor:pointer; }}
  #vp-sendbtn:hover {{ background:#2563eb; }}
</style>
<script>
(function(){{
var wsUrl = '{ws_url}';
var llmModel = '{llm_model}';
var ttsVoice = '{tts_voice}';
var $ = function(id){{ return document.getElementById(id); }};
var orb = $('vp-orb'), label = $('vp-label'), chat = $('vp-chat'), count = $('vp-count');
var textin = $('vp-textin'), sendbtn = $('vp-sendbtn'), stopbtn = $('vp-stop');

var ws = null, rec = null, audioCtx = null;
var state = 'idle';
var conversation = [];
var speechBuf = '';
var silenceTimer = null;
var audioSources = [];

function setState(s) {{
  state = s;
  orb.className = s;
  var labels = {{idle:'Idle',listening:'Listening',thinking:'Thinking',speaking:'Speaking'}};
  label.textContent = labels[s]||s;
}}

function addMsg(role, text) {{
  conversation.push({{role:role,content:text}});
  try {{ sessionStorage.setItem('voice_conversation', JSON.stringify(conversation)); }} catch(e){{}}
  var d = document.createElement('div');
  d.className = 'vm '+role;
  d.textContent = text;
  chat.appendChild(d);
  chat.scrollTop = chat.scrollHeight;
}}

function updLastAsst(text) {{
  var last = chat.lastElementChild;
  if (last && last.classList.contains('asst')) {{
    last.textContent += text;
    if (conversation.length > 0) {{
      var le = conversation[conversation.length-1];
      if (le.role==='assistant') le.content += text;
    }}
    chat.scrollTop = chat.scrollHeight;
  }} else {{
    addMsg('assistant', text);
  }}
}}

function wsConnect() {{
  try {{ ws = new WebSocket(wsUrl); }} catch(e) {{ label.textContent='WS failed'; return; }}
  ws.onopen = function() {{ setState('idle'); startListening(); }};
  ws.onmessage = function(e) {{
    try {{ var msg = JSON.parse(e.data); }} catch(x) {{ return; }}
    switch(msg.type) {{
      case 'status':
        if (msg.state==='thinking') {{ stopListening(); setState('thinking'); }}
        else if (msg.state==='speaking') setState('speaking');
        else if (msg.state==='done') {{
          setState('idle');
          setTimeout(startListening, 600);
        }}
        break;
      case 'text':
        updLastAsst(msg.data);
        break;
      case 'audio':
        playPcm(msg.pcm, msg.sr||22050);
        break;
      case 'error':
        addMsg('assistant','[Error: '+msg.data+']');
        setState('idle');
        setTimeout(startListening, 1000);
        break;
    }}
  }};
  ws.onclose = function() {{ setTimeout(wsConnect, 2000); }};
  ws.onerror = function() {{ ws.close(); }};
}}

function startListening() {{
  if (state==='speaking'||state==='thinking') return;
  var SR = window.SpeechRecognition||window.webkitSpeechRecognition;
  if (!SR) {{ label.textContent='STT n/a'; return; }}
  try {{ rec = new SR(); }} catch(e){{ return; }}
  rec.continuous = true;
  rec.interimResults = true;
  rec.lang = 'en-US';
  rec.onresult = function(e) {{
    for (var i=e.resultIndex; i<e.results.length; i++) {{
      if (e.results[i].isFinal) {{
        var t = e.results[i][0].transcript.trim();
        if (!t) continue;
        speechBuf += (speechBuf?' ':'') + t;
        clearTimeout(silenceTimer);
        silenceTimer = setTimeout(function() {{
          if (speechBuf && state!=='thinking' && state!=='speaking') {{
            var msg = speechBuf;
            speechBuf = '';
            sendText(msg);
          }}
        }}, 1200);
      }}
    }}
  }};
  rec.onerror = function() {{ setTimeout(startListening, 1000); }};
  rec.onend = function() {{
    if (state==='listening'||state==='idle') setTimeout(startListening, 300);
  }};
  try {{ rec.start(); setState('listening'); }} catch(e){{}}
}}

function stopListening() {{
  if (rec) {{ try{{rec.stop();}}catch(e){{}} rec=null; }}
  clearTimeout(silenceTimer);
}}

function playPcm(b64, sr) {{
  try {{
    if (!audioCtx) audioCtx = new (window.AudioContext||window.webkitAudioContext)();
    var bin = atob(b64), len = bin.length;
    var bytes = new Uint8Array(len);
    for (var i=0; i<len; i++) bytes[i] = bin.charCodeAt(i);
    var frames = Math.floor(len/2);
    var buf = audioCtx.createBuffer(1, frames, sr);
    var ch = buf.getChannelData(0);
    var view = new Int16Array(bytes.buffer, bytes.byteOffset, frames);
    for (var i=0; i<frames; i++) ch[i] = view[i]/32768;
    var src = audioCtx.createBufferSource();
    src.buffer = buf;
    src.connect(audioCtx.destination);
    audioSources.push(src);
    src.onended = function() {{
      var idx = audioSources.indexOf(src);
      if (idx>=0) audioSources.splice(idx,1);
    }};
    src.start();
  }} catch(e){{ console.error(e); }}
}}

function stopAllAudio() {{
  audioSources.forEach(function(s) {{ try{{s.stop()}}catch(e){{}} }});
  audioSources = [];
}}

function sendText(text) {{
  if (!text.trim() || !ws || ws.readyState!==WebSocket.OPEN) return;
  stopListening();
  speechBuf = '';
  clearTimeout(silenceTimer);
  stopAllAudio();
  addMsg('user', text.trim());
  var payload = {{type:'text',data:text.trim()}};
  if (llmModel) payload.model = llmModel;
  if (ttsVoice) payload.voice = ttsVoice;
  ws.send(JSON.stringify(payload));
}}

sendbtn.addEventListener('click', function(){{ sendText(textin.value); textin.value=''; }});
textin.addEventListener('keydown', function(e){{ if(e.key==='Enter'){{ sendText(textin.value); textin.value=''; }} }});
stopbtn.addEventListener('click', function(){{ cleanup(); }});

function saveConversation() {{
  try {{ sessionStorage.setItem('voice_conversation', JSON.stringify(conversation)); }} catch(e){{}}
}}

function cleanup() {{
  stopListening();
  if (ws) {{ ws.onclose=null; try{{ws.close()}}catch(e){{}} ws=null; }}
  if (audioCtx) {{ try{{audioCtx.close()}}catch(e){{}} audioCtx=null; }}
  saveConversation();
  setState('idle');
}}

window.addEventListener('beforeunload', function() {{
  saveConversation();
}});

if (document.readyState==='loading') {{
  document.addEventListener('DOMContentLoaded', wsConnect);
}} else {{
  wsConnect();
}}
}})();
</script>
</div>"""


# --- Streamlit UI ---
# Sidebar: model/voice selection, TTS toggle, system prompt, voice mode toggle, clear chat
# Main area: chat message history rendered via st.chat_message
# Hidden form bridges browser speech recognition voice input to handle_input
st.title("AI Assistant")

# --- Session State & Audio Queue Initialization ---
if "messages" not in st.session_state:
    st.session_state.messages = []
if "tts_enabled" not in st.session_state:
    st.session_state.tts_enabled = True
if "voice_mode" not in st.session_state:
    st.session_state.voice_mode = False

_init_audio_queue()

# --- Sidebar: Settings & Voice Controls ---
with st.sidebar:
    st.header("Settings")
    model_list = get_local_models()
    selected_model = st.selectbox("Model", model_list or ["qwen3.5:latest"])

    st.session_state.tts_enabled = st.checkbox("TTS Enabled", value=True)

    if "system_prompt" not in st.session_state:
        st.session_state.system_prompt = "You are a helpful assistant. Keep responses concise."
    st.session_state.system_prompt = st.text_area(
        "System Prompt",
        value=st.session_state.system_prompt,
        height=80,
        label_visibility="collapsed",
        placeholder="System prompt...",
    )

    piper_voices = get_piper_voices()
    if not piper_voices:
        piper_voices = ["en_GB-alba-medium", "en_US-lessac-medium", "en_GB-cori-medium"]
    selected_voice = st.selectbox("Voice", piper_voices)

    st.divider()
    st.subheader("Voice Mode")

    if st.session_state.pop("_stop_vm", False):
        st.session_state.voice_toggle = False

    st.toggle("Enable Voice Mode", key="voice_toggle",
              help="Enables hands-free voice conversation")

    if "voice_toggle" not in st.session_state:
        st.session_state.voice_toggle = False
    st.session_state.voice_mode = st.session_state.voice_toggle

    if st.session_state.voice_mode:
        st.caption("Voice mode active — listening continuously")
        st.html(
            """
<div id="vm-status" style="font-size:12px;color:#4ade80;margin-bottom:4px;">&#9679; Initializing...</div>
<script>
(function() {
    setInterval(function() { window._lastSpeechText = ''; }, 10000);

    if (window.__hfRec) {
        var el = document.getElementById('vm-status');
        if (el) el.innerHTML = '&#9679; Listening...';
        return;
    }

    var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
        var el = document.getElementById('vm-status');
        if (el) el.textContent = 'Not supported';
        return;
    }

    var rec = null, running = true;
    var buf = '', timer = null;

    function upd(html) { var el = document.getElementById('vm-status'); if (el) el.innerHTML = html; }

    function trySubmit(text) {
        text = (text||'').trim();
        if (!text || text === window._lastSpeechText) return;
        window._lastSpeechText = text;
        upd('&#9679; ' + text.slice(0,50));
        var form = document.querySelector('[data-testid="stForm"]');
        if (!form) { upd('&#9679; Form not found'); return; }
        var input = form.querySelector('input');
        if (!input) { upd('&#9679; Input not found'); return; }
        var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(input, text);
        input.dispatchEvent(new Event('input', {bubbles:true}));
        setTimeout(function() {
            var btn = form.querySelector('button');
            if (btn && !btn.disabled) btn.click();
        }, 100);
    }

    function start() {
        if (!running) return;
        rec = new SR();
        window.__hfRec = rec;
        rec.continuous = true;
        rec.interimResults = false;
        rec.lang = 'en-US';
        rec.onresult = function(e) {
            try {
                for (var i = e.resultIndex; i < e.results.length; i++) {
                    if (!e.results[i].isFinal) continue;
                    buf += (buf?' ':'') + e.results[i][0].transcript.trim();
                    clearTimeout(timer);
                    timer = setTimeout(function() { var m = buf; buf = ''; if (m) trySubmit(m); }, 1500);
                }
            } catch(_) {}
        };
        rec.onerror = function() { if (running) setTimeout(start, 2000); };
        rec.onend = function() { if (buf) { var m = buf; buf = ''; trySubmit(m); } else if (running) setTimeout(start, 500); };
        try { rec.start(); upd('&#9679; Listening...'); } catch(e) {
            upd('&#9679; Click page to enable mic...');
            var f = function() { document.removeEventListener('click', f); setTimeout(start, 200); };
            document.addEventListener('click', f);
        }
    }

    setTimeout(start, 3000);
    window.addEventListener('beforeunload', function() { running = false; if (rec) try { rec.stop(); } catch(e) {} });
})();
</script>
""",
            unsafe_allow_javascript=True,
        )

        if st.button("Stop Voice Mode", use_container_width=True):
            st.session_state._stop_vm = True
            st.session_state.voice_mode = False
            st.rerun()
    else:
        st.caption("Toggle on for instant voice conversation")
        st.html(
            """
            <style>
                #voice-btn {
                    padding: 8px 16px; font-size: 14px; cursor: pointer;
                    border-radius: 4px; border: 1px solid #555; background: #4CAF50; color: #fff;
                    width: 100%; margin-top: 4px;
                }
                #voice-btn:hover { background: #45a049; }
                #voice-btn.listening { background: #22c55e; }
                #voice-status { font-size: 12px; min-height: 18px; margin-top: 2px; }
            </style>
            <button id="voice-btn">Speak Command</button>
            <div id="voice-status"></div>
            <script>
            (function() {
                var SR = window.SpeechRecognition || window.webkitSpeechRecognition;
                var btn = document.getElementById('voice-btn');
                var status = document.getElementById('voice-status');
                if (!SR) { status.textContent = 'Not supported'; btn.disabled = true; return; }
                btn.addEventListener('click', function() {
                    if (btn.disabled) return;
                    btn.disabled = true; btn.className = 'listening';
                    btn.textContent = 'Listening...'; status.textContent = 'Speak now...';
                    var r = new SR(); r.lang = 'en-US'; r.continuous = false; r.interimResults = false;
                    var timeout = setTimeout(function() {
                        try { r.stop(); } catch(e) {}
                        status.textContent = 'Timed out'; btn.disabled = false; btn.className = '';
                        btn.textContent = 'Speak Command';
                    }, 10000);
                    r.onresult = function(e) {
                        clearTimeout(timeout);
                        var text = e.results[0][0].transcript;
                        status.textContent = 'Done!';
                        var form = document.querySelector('[data-testid="stForm"]');
                        if (form) {
                            var inp = form.querySelector('input');
                            if (inp) {
                                var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                                setter.call(inp, text);
                                inp.dispatchEvent(new Event('input', {bubbles:true}));
                                setTimeout(function() {
                                    var btn2 = form.querySelector('button');
                                    if (btn2 && !btn2.disabled) btn2.click();
                                }, 100);
                            }
                        }
                        btn.disabled = false; btn.className = '';
                        btn.textContent = 'Speak Command';
                    };
                    r.onerror = r.onend = function() {
                        clearTimeout(timeout);
                        btn.disabled = false; btn.className = '';
                        btn.textContent = 'Speak Command';
                    };
                    try { r.start(); } catch(err) {
                        status.textContent = 'Error'; btn.disabled = false;
                        btn.className = ''; btn.textContent = 'Speak Command';
                        clearTimeout(timeout);
                    }
                });
            })();
            </script>
            """,
            unsafe_allow_javascript=True,
        )

    if st.button("Clear Chat"):
        st.session_state.messages = []
        st.rerun()

# --- Main Area: Hidden Voice Form ---
# Hidden form for voice submission (bypasses st.chat_input)
st.markdown("""<style>[data-testid="stForm"] { position:fixed; left:-9999px; top:-9999px; width:1px; height:1px; overflow:hidden; }</style>""",
            unsafe_allow_html=True)
with st.form("hf_chat_form"):
    st.text_input("", key="hf_chat_cmd", label_visibility="collapsed")
    st.form_submit_button("Send", use_container_width=True)
voice_input = st.session_state.get("hf_chat_cmd", "").strip()
last = st.session_state.get("_hf_last_cmd", "")
_new_msg = False
if voice_input and voice_input != last:
    st.session_state._hf_last_cmd = voice_input
    handle_input(voice_input, selected_model, selected_voice)
    _new_msg = True

# --- Main Area: Chat Input & Message History ---
input_placeholder = "Type a message..." if not st.session_state.get("voice_mode", False) else "Voice mode active — type or speak"
if prompt := st.chat_input(input_placeholder):
    handle_input(prompt, selected_model, selected_voice)
    _new_msg = True

if not _new_msg:
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])


