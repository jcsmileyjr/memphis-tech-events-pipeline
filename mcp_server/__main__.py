"""Entry point: `python -m mcp_server` serves the tools over stdio."""

from mcp_server.server import mcp

if __name__ == "__main__":
    # stdio only. Nothing here may print to stdout: that channel carries the protocol.
    mcp.run(transport="stdio")
