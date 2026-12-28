# Installing the Bulko MCP server in Cline

Bulko is a hosted remote MCP server. Nothing needs to be built or installed locally.

- Endpoint (Streamable HTTP): `https://bulko.io/mcp`
- Auth: a Bulko API key in the `Authorization` header is needed for campaigns, verification, replies and suppressions. Without a key, `create_account`, `confirm_account`, `list_credit_packs` and `check_domain` work, so Cline can get a key for you: it sends a 6-digit code to your email and returns the key after you type the code.

## Steps

1. Open the Cline MCP settings file (`cline_mcp_settings.json`): MCP Servers, Installed, Configure MCP Servers.
2. Add this entry to `mcpServers`:

```json
{
  "mcpServers": {
    "bulko": {
      "type": "streamableHttp",
      "url": "https://bulko.io/mcp",
      "disabled": false,
      "autoApprove": []
    }
  }
}
```

3. With an API key, add a header to the same entry:

```json
"headers": { "Authorization": "Bearer YOUR_BULKO_API_KEY" }
```

4. Save the file. Cline connects and lists the tools.

## Check

Ask Cline: "Check the SPF, DKIM and DMARC setup of example.com with Bulko."

`launch_campaign` sends real email and uses credits. Keep it out of `autoApprove`, so Cline asks you to confirm the subject, body and recipient count first.

If the client has no remote MCP support, use the local stdio bridge from the README: `npx -y github:blureshot/bulko-mcp` (Node 18+).
