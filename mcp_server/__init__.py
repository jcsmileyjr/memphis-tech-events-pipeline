"""Read-only MCP server over the Memphis tech events data.

It talks to the local read-only stats API (api/) over HTTP GET and nothing else: it has no
database driver, no database credentials, and no write path. Run it with
`python -m mcp_server` (an AI client starts it for you). See docs/mcp-server.md.
"""
