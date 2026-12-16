"""MCP Client Distributor — central orchestration UI.

Persistent tool catalogs for MCP servers (PDF2Audio),
request routing, and reasoning via remote Ollama
(OpenAI-compatible /v1). No Hugging Face dependency.

Transport uses the `mcp` SDK directly (Streamable HTTP primary,
SSE fallback) because the smolagents bundled client only speaks
the legacy SSE handshake.
"""

import asyncio
import os

import gradio as gr

try:
    from smolagents import OpenAIServerModel, CodeAgent, Tool
    HAS_SMOLAGENTS = True
except ImportError:
    HAS_SMOLAGENTS = False

try:
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    from mcp.client.sse import sse_client
    HAS_MCP_SDK = True
except ImportError:
    HAS_MCP_SDK = False

LLM_BASE_URL = os.getenv(
    "LLM_BASE_URL", "http://192.168.1.16:11434/v1")
LLM_MODEL = os.getenv("LLM_MODEL", "qwen3-coder:latest")

SERVERS = {
    "pdf2audio": {
        "url": os.getenv(
            "PDF2AUDIO_MCP_URL",
            "http://pdf2audio-mcp-http:8523/mcp"),
        "fallback": os.getenv(
            "PDF2AUDIO_MCP_FALLBACK_URL",
            "http://pdf2audio-mcp-sse:8524/sse"),
    },
    "pdf-reader": {
        "url": os.getenv("PDF_READER_MCP_URL", ""),
        "fallback": "",
    },
    "pdf-tutor": {
        "url": os.getenv("PDF_TUTOR_MCP_URL", ""),
        "fallback": "",
    },
}

CALL_TIMEOUT = int(os.getenv("MCP_CALL_TIMEOUT", "300"))


def _session_client(url):
    if url.rstrip("/").endswith("/sse"):
        return sse_client(url)
    return streamablehttp_client(url)


async def _list_tools(url):
    async with _session_client(url) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.list_tools()
            return [
                {"name": t.name,
                 "description": t.description or "",
                 "schema": t.inputSchema or {}}
                for t in result.tools
            ]


async def _call_tool(url, name, args):
    async with _session_client(url) as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(name, args)
            parts = []
            for block in result.content:
                text = getattr(block, "text", None)
                if text is not None:
                    parts.append(text)
                else:
                    parts.append(str(block))
            return "\n".join(parts)


def _run(coro, timeout=CALL_TIMEOUT):
    async def _wrapped():
        return await asyncio.wait_for(coro, timeout)
    return asyncio.run(_wrapped())


class MCPConnectionManager:
    """Tool catalogs for many servers, fetched once and reused.
    Sessions are short-lived per call; catalogs persist."""

    def __init__(self):
        self.catalogs = {}  # name -> (url, [tool dicts])
        self.errors = {}

    def connect(self, name, url):
        if not url:
            raise ValueError(f"No URL configured for {name}")
        if name in self.catalogs:
            return len(self.catalogs[name][1])
        last_error = None
        for candidate in (url, SERVERS[name].get("fallback", "")):
            if not candidate:
                continue
            try:
                tools = _run(_list_tools(candidate), timeout=60)
                self.catalogs[name] = (candidate, tools)
                self.errors.pop(name, None)
                return len(tools)
            except Exception as e:
                last_error = e
        self.errors[name] = str(last_error)
        raise RuntimeError(f"{name}: {last_error}")

    def connect_all(self):
        result = {}
        for name, cfg in SERVERS.items():
            if not cfg["url"]:
                result[name] = "not configured"
                continue
            try:
                n = self.connect(name, cfg["url"])
                result[name] = f"connected ({n} tools)"
            except Exception as e:
                result[name] = f"failed: {e}"
        return result

    def server_url(self, name):
        return self.catalogs.get(name, (None, []))[0]

    def schemas_for(self, name):
        return self.catalogs.get(name, (None, []))[1]

    def status(self):
        out = {}
        for name, cfg in SERVERS.items():
            if name in self.catalogs:
                out[name] = (f"connected "
                             f"({len(self.catalogs[name][1])} tools)")
            elif not cfg["url"]:
                out[name] = "not configured"
            else:
                out[name] = f"error: {self.errors.get(name, 'not connected')}"
        return out


manager = MCPConnectionManager()


class MCPTool(Tool):
    """smolagents Tool backed by one MCP server tool."""

    def __init__(self, server_url, name, description, schema):
        super().__init__()
        self.server_url = server_url
        self.name = name
        self.description = description or name
        props = (schema or {}).get("properties", {})
        required = set((schema or {}).get("required", []))
        inputs = {}
        for pname, pspec in props.items():
            entry = {"type": pspec.get("type", "string"),
                     "description": pspec.get("description", pname)}
            if pname in required:
                entry["nullable"] = False
            inputs[pname] = entry
        self.inputs = inputs
        self.output_type = "string"

    def forward(self, **kwargs):
        return _run(_call_tool(self.server_url, self.name, kwargs))


def route_request(message):
    text = (message or "").lower()
    if any(x in text for x in (
            "podcast", "audiobook",
            "generate audio", "make audio")):
        return "pdf2audio"
    if any(x in text for x in (
            "teach me", "tutor", "quiz me", "explain this pdf")):
        return "pdf-tutor"
    return "pdf2audio"


def get_model():
    return OpenAIServerModel(
        model_id=LLM_MODEL,
        api_base=LLM_BASE_URL,
        api_key="ollama",
    )


def tools_for_server(name):
    url, schemas = manager.catalogs.get(name, (None, []))
    return [MCPTool(url, s["name"], s["description"], s["schema"])
            for s in schemas]


def chat(message, history):
    if not HAS_SMOLAGENTS or not HAS_MCP_SDK:
        return history + [[message or "",
                           "smolagents/mcp SDK is not installed."]], ""
    if not (message or "").strip():
        return history, ""

    target = route_request(message)
    tools = tools_for_server(target)
    if not tools:
        for name in manager.catalogs:
            tools.extend(tools_for_server(name))
        target = target + " (fallback: all connected tools)"
    if not tools:
        return (history + [[message or "",
                            "Not connected to any MCP server. "
                            "Use Server Status to connect."]], "")

    prompt = message or ""
    try:
        agent = CodeAgent(
            tools=tools, model=get_model(),
            additional_authorized_imports=["json"])
        response = str(agent.run(
            f"[Route: {target}]\n{prompt}"))
    except Exception as e:
        response = f"Error: {e}"
    return history + [[prompt, response]], ""


with gr.Blocks(title="MCP Client Distributor") as demo:
    gr.Markdown("# MCP Client Distributor")
    gr.Markdown("One chat → routed to the PDF2Audio MCP server. "
                f"Reasoning: {LLM_MODEL} via remote Ollama.")

    with gr.Tab("Chat"):
        chatbot = gr.Chatbot(label="Assistant", height=420)
        msg = gr.Textbox(label="Message", lines=2,
                         placeholder="e.g. make a podcast about ...")
        send_btn = gr.Button("Send", variant="primary", size="lg")
        clear_btn = gr.Button("Clear", variant="secondary")

    with gr.Tab("Server Status"):
        status_box = gr.Textbox(label="MCP servers", lines=8,
                                interactive=False)
        with gr.Row():
            connect_btn = gr.Button("Connect all", variant="primary")
            refresh_btn = gr.Button("Refresh status")

    def _fmt_status():
        return "\n".join(f"{k}: {v}"
                         for k, v in manager.status().items())

    def _connect_all():
        manager.connect_all()
        return _fmt_status()

    def _chat(m, h):
        return chat(m, h or [])

    send_btn.click(_chat, inputs=[msg, chatbot],
                   outputs=[chatbot, msg])
    msg.submit(_chat, inputs=[msg, chatbot],
               outputs=[chatbot, msg])
    clear_btn.click(lambda: ([], ""), outputs=[chatbot, msg])
    connect_btn.click(_connect_all, outputs=status_box)
    refresh_btn.click(_fmt_status, outputs=status_box)
    demo.load(_connect_all, outputs=status_box)

demo.launch(server_name="0.0.0.0", server_port=7860, share=False,
            max_file_size=os.getenv("DISTRIBUTOR_MAX_UPLOAD", "200mb"))
