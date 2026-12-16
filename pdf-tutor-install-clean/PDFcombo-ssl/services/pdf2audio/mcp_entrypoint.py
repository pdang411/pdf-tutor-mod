import argparse
import os
from mcp_server import mcp

parser = argparse.ArgumentParser()

parser.add_argument(
    "--transport",
    choices=[
        "stdio",
        "sse",
        "streamable-http",
    ],
    default=os.getenv(
        "MCP_TRANSPORT",
        "streamable-http",
    ),
)

parser.add_argument(
    "--host",
    default=os.getenv(
        "MCP_HOST",
        "0.0.0.0",
    ),
)

parser.add_argument(
    "--port",
    type=int,
    default=int(
        os.getenv("MCP_PORT", "8523")
    ),
)

args = parser.parse_args()

if args.transport == "stdio":
    mcp.run(transport="stdio")
else:
    mcp.settings.host = args.host
    mcp.settings.port = args.port
    mcp.run(transport=args.transport)
