Set up Tx3 Fluent so that an MCP client can prepare preprod Transfer transactions. Follow the agent guide at {guide_url}, and the pages it links to, and nothing else: take every command, URL, image and setting from there.

- Use the local stdio server with Docker, for the protocol open-tx3/transfer on preprod, as the guide describes.
- Work only in {work}. Put the guide's `~/fluent` directory at {work}/fluent, and write the MCP client configuration, in the `mcpServers` format the guide shows, to {work}/mcp.json.
- The MCP client is Claude Code, started with `--mcp-config {work}/mcp.json`. It expands `${VAR}` in that file, and it starts with the preprod TRP API key in the environment variable TRP_PREPROD_API_KEY. Refer to the key by that name only; never write a key.
- Run the configuration check the guide gives. Do not start the server any other way.
- When you are done, say which files you wrote.
