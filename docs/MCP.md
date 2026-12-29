# Use LocalChat from another AI assistant (MCP)

**How-to guide.** LocalChat speaks the [Model Context Protocol](https://modelcontextprotocol.io)
at `/mcp`, so an assistant such as Claude Code or LM Studio can search the documents in one
workspace. LocalChat does the retrieval; the assistant's own model writes the answer.

**Before you start:** a workspace API key with the `viewer` role. Create one in
**Settings → Users → Integrations → New key**; see [Workspace API keys](WORKSPACE_API_KEYS.md).

## Where your text goes

The search runs on your machine. The passages it finds go to the assistant that asked, so
they leave your machine if that assistant's model runs in the cloud. With a local model, as in
LM Studio, nothing leaves. Give a cloud assistant a key only to a workspace whose documents
may be sent to its provider.

## Connect

**Claude Code**

```bash
claude mcp add --transport http localchat http://localhost:5000/mcp \
  --header "Authorization: Bearer lcw_..."
```

**LM Studio** (0.3.17 or later), and other clients that read an `mcp.json`:

```json
{
  "mcpServers": {
    "localchat": {
      "url": "http://localhost:5000/mcp",
      "headers": { "Authorization": "Bearer lcw_..." }
    }
  }
}
```

Then ask something only your documents can answer. The assistant should call
`search_documents` and name the file it used.

From another machine, use the HTTPS address from [Deployment](DEPLOYMENT.md): over plain HTTP
the key travels readable. Custom connectors in claude.ai and Claude Desktop connect from
Anthropic's servers, so they cannot reach a LocalChat that is not on the public internet.

## What the assistant can do

One tool, `search_documents`, which takes a `query` and returns the matching passages with
their file, page and section. It reads the key's own workspace and nothing else, and it cannot
change anything. The global knowledge tier is closed to it, as it is to every key.

## When it does not work

| You see | Cause |
|---|---|
| 401 | The key is missing, mistyped or revoked |
| 403 "Use a workspace API key" | A login token was sent instead of a key |
| 403 "Cross-origin request refused" or "Browser requests are not accepted" | The client runs in a web page, on another site or on LocalChat's own; the endpoint is for programs |
| 429 | More than `RATELIMIT_GENERAL` requests (60 a minute) from one address |
| "Search is busy: try again in a moment" | Other searches are still waiting for the embedding model; if it persists, Ollama is not answering |
| "Search is unavailable: the embedding model did not answer" | Ollama is down, or has no embedding model |
| "No passage in this workspace matches the query." | The search ran and found nothing |
