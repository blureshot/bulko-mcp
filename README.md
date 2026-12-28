# Bulko MCP server

[![Bulko MCP connector](https://glama.ai/mcp/connectors/io.bulko/cold-email/badges/score.svg)](https://glama.ai/mcp/connectors/io.bulko/cold-email)

Send B2B cold email campaigns, verify addresses, check suppressions and read classified replies from Claude Code, Cursor, VS Code, Windsurf, Codex or any other MCP client. [Bulko](https://bulko.io) is a pay-as-you-go email platform: SMTP relay, campaign platform and email verifier on one account, no subscription.

- **Remote endpoint (Streamable HTTP):** `https://bulko.io/mcp`
- **Official MCP Registry:** `io.bulko/cold-email`
- **Docs:** https://bulko.io/en/mcp/
- **Auth:** `Authorization: Bearer <Bulko API key>`, or OAuth sign-in in claude.ai and ChatGPT. Create a key in the Bulko dashboard under API keys. The key is passed to the Bulko REST API on each call and is not stored by the MCP server.
- **No account yet?** Agents can sign up themselves: `create_account` and `confirm_account` need no key (see below).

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
| `create_account` | Step 1 of sign-up, no key needed: emails a 6-digit code to the owner (`accept_terms: true` required) | Write |
| `confirm_account` | Step 2, no key needed: checks the code and returns an API key, shown once | Write |
| `list_credit_packs` | Credit packs and pay-as-you-go prices, no key needed | Read |
| `buy_credits` | Returns a Stripe payment link for a pack or an amount; charges nothing, a person pays | Write |
| `check_domain` | MX, SPF, DKIM, DMARC and blocklist grade of any domain, no key needed | Read |

`launch_campaign` is annotated as destructive, and the server instructs the assistant to confirm the subject, body and recipient count with you before sending. Read-only tools carry `readOnlyHint`, so clients can run them without a prompt.

## Agents can sign up themselves

No captcha. The account owner only types a 6-digit code from an email.

1. `create_account` with the owner's email and `accept_terms: true` (the owner accepts the [Terms](https://bulko.io/en/terms-of-service/) and the [Acceptable Use Policy](https://bulko.io/en/acceptable-use/)). The tool needs no key or sign-in.
2. Ask the owner for the code from the email "Your Bulko code", then `confirm_account` returns an API key (shown once). New accounts get the same welcome credits as the website sign-up; an existing account gets an extra key and no extra credits.
3. Pass the key as the `api_key` argument of the other tools, or as the `Authorization: Bearer` header.
4. `list_credit_packs`, then `buy_credits` returns a payment link that a person opens to pay.

Sending is unchanged: a sending domain must be verified in the dashboard, new senders start with conservative limits, and content checks apply. Limits: a code is valid for 15 minutes with 5 attempts, 3 codes per address and 5 per IP per hour; disposable addresses are refused.

The same flow over REST: `POST /api/v1/signup`, `POST /api/v1/signup/confirm`, `GET /api/v1/packs`, `POST /api/v1/checkout` ([OpenAPI](https://bulko.io/api/v1/openapi.yaml)). Discovery: [mcp.json](https://bulko.io/.well-known/mcp.json), [server-card.json](https://bulko.io/.well-known/mcp/server-card.json), [agent-card.json](https://bulko.io/.well-known/agent-card.json).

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

### Gemini CLI

```bash
gemini extensions install https://github.com/blureshot/bulko-mcp
```

The extension manifest `gemini-extension.json` connects Gemini CLI to the remote endpoint. Pass your key as the `api_key` argument of a tool, or let the assistant create an account with `create_account` and `confirm_account`.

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
