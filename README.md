# Bulko MCP server

[![Bulko MCP connector](https://glama.ai/mcp/connectors/io.bulko/cold-email/badges/score.svg)](https://glama.ai/mcp/connectors/io.bulko/cold-email)

Send B2B cold email campaigns, verify addresses, check suppressions and read classified replies from Claude Code, Cursor, VS Code, Windsurf, Codex or any other MCP client. [Bulko](https://bulko.io) is a pay-as-you-go email platform: SMTP relay, campaign platform and email verifier on one account, no subscription.

- **Remote endpoint (Streamable HTTP):** `https://bulko.io/mcp`
- **Official MCP Registry:** `io.bulko/cold-email`
- **Docs:** https://bulko.io/en/mcp/
- **Auth:** `Authorization: Bearer <Bulko API key>`. Create a key in the Bulko dashboard under API keys. The key is passed to the Bulko REST API on each call and is not stored by the MCP server.

## Tools

| Tool | What it does | Type |
| --- | --- | --- |
| `get_account_balance` | Email, verify and AI credits left, total emails sent | Read |
| `list_smtp_accesses` | SMTP relay logins (smtp.bulko.io, ports 587/465) with usage counters, passwords never returned | Read |
| `launch_campaign` | Creates a campaign and starts sending right away, 1 email credit per recipient | **Sends email** |
| `get_campaign_stats` | Sent, delivered, bounced, opens, clicks, replies, unsubscribes | Read |
| `import_subscribers` | Adds up to 10,000 addresses to a list, skips invalid, duplicate and suppressed ones | Write |
| `list_replies` | Replies collected from your connected mailbox (IMAP) with AI classification | Read |
| `list_suppressions` | Unsubscribed, hard bounce, complaint and blocked addresses | Read |
| `check_suppression` | Whether one address is suppressed, and why | Read |
| `verify_email` | Real-time check: valid, invalid, accept_all or unknown, plus flags | Write (1 verify credit) |
| `create_verify_job` | Queues up to 100,000 addresses for verification | Write |
| `list_verify_jobs` | Recent verification jobs with status and counts | Read |
| `get_verify_job` | Status and counts of one job | Read |
| `get_verify_job_results` | Per-address results, page by page | Read |

`launch_campaign` is annotated as destructive, and the server instructs the assistant to confirm the subject, body and recipient count with you before sending. Read-only tools carry `readOnlyHint`, so clients can run them without a prompt.

## Connect

Claude Code:

```bash
claude mcp add --transport http bulko https://bulko.io/mcp \
  --header "Authorization: Bearer $BULKO_API_KEY"
```

Cursor (`~/.cursor/mcp.json`):

```json
{
  "mcpServers": {
    "bulko": {
      "url": "https://bulko.io/mcp",
      "headers": { "Authorization": "Bearer your_bulko_api_key" }
    }
  }
}
```

VS Code (`.vscode/mcp.json`):

```json
{
  "servers": {
    "bulko": { "type": "http", "url": "https://bulko.io/mcp",
               "headers": { "Authorization": "Bearer ${input:bulko-key}" } }
  },
  "inputs": [{ "id": "bulko-key", "type": "promptString", "description": "Bulko API key", "password": true }]
}
```

Codex CLI (`~/.codex/config.toml`):

```toml
[mcp_servers.bulko]
url = "https://bulko.io/mcp"
bearer_token_env_var = "BULKO_API_KEY"
```

Windsurf and Claude Desktop: https://bulko.io/en/mcp/

### Local stdio (for clients without remote MCP support)

This repository contains a small stdio bridge to the hosted server, built on [mcp-remote](https://github.com/geelen/mcp-remote):

```json
{
  "mcpServers": {
    "bulko": {
      "command": "npx",
      "args": ["-y", "github:blureshot/bulko-mcp"],
      "env": { "BULKO_API_KEY": "your_bulko_api_key" }
    }
  }
}
```

All work runs on Bulko servers; the bridge only relays MCP messages.

## One-click install

Both links add the server with a placeholder key. After installing, open the MCP settings of your editor and replace `YOUR_BULKO_API_KEY` with your own Bulko API key.

- [Add to Cursor](cursor://anysphere.cursor-deeplink/mcp/install?name=bulko&config=eyJ1cmwiOiJodHRwczovL2J1bGtvLmlvL21jcCIsImhlYWRlcnMiOnsiQXV0aG9yaXphdGlvbiI6IkJlYXJlciBZT1VSX0JVTEtPX0FQSV9LRVkifX0%3D)
- [Add to VS Code](vscode:mcp/install?%7B%22name%22%3A%22bulko%22%2C%22type%22%3A%22http%22%2C%22url%22%3A%22https%3A%2F%2Fbulko.io%2Fmcp%22%2C%22headers%22%3A%7B%22Authorization%22%3A%22Bearer%20YOUR_BULKO_API_KEY%22%7D%7D)

## Agent skill

`skills/bulko/SKILL.md` is an [Agent Skill](https://docs.claude.com/en/docs/claude-code/skills) that teaches an agent when and how to use Bulko: the campaign workflow, the rule to confirm with you before `launch_campaign`, and domain-authentication checks. Copy the `skills/bulko` folder into `~/.claude/skills/` (Claude Code) or your agent's skills directory.

## Example prompts

- "How many email credits do I have left?"
- "Verify these 300 addresses and give me only the valid ones."
- "Import the valid ones into a list called Q1 SaaS founders and draft a short intro email. Show me before sending."
- "How is campaign 1234 doing? Any positive replies?"

## Pricing

Emails are sold as one-time packages from $5 for 5,000 emails, no monthly subscription, unused credits never expire. Campaigns and SMTP relay share the same email credits; the email verifier has its own credits. Current prices: https://bulko.io/en/pricing/

## Rules

Bulko allows B2B outreach to business addresses under its [acceptable use policy](https://bulko.io/en/acceptable-use/). Purchased lists and personal addresses are not allowed. Mail is sent only from your own verified domain.

## Related

- REST API and OpenAPI spec: https://bulko.io/api/v1/openapi.yaml
- Webhooks guide: https://bulko.io/en/smtp-relay/webhooks/
- Free tools: [DKIM checker](https://bulko.io/en/validators/dkim-checker/), [blacklist checker](https://bulko.io/en/validators/blacklist-checker/), [DMARC generator](https://bulko.io/en/validators/dmarc-generator/)

## License

MIT
