"""Pokretanje MCP servera samostalno (za MCP Inspector / Claude Code):

    uv run python -m app.mcp                      # stdio
    uv run python -m app.mcp --http --port 8001   # streamable HTTP na /mcp
"""

import argparse

from app.mcp.server import create_server

parser = argparse.ArgumentParser(description="The Cut booking MCP server")
parser.add_argument("--http", action="store_true", help="streamable HTTP umesto stdio")
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8001)
args = parser.parse_args()

server = create_server()
if args.http:
    server.run(transport="http", host=args.host, port=args.port)
else:
    server.run()
