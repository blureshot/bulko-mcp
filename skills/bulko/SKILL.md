---
name: bulko
description: Send B2B cold email campaigns, verify email addresses, check suppressions and read classified replies through Bulko (bulko.io), a pay-as-you-go email platform with SMTP relay. Use when the user wants to run or monitor an outreach campaign, clean an email list before sending, check whether an address is suppressed, read replies or bounces, or check Bulko credits and SMTP logins.
---

# Bulko

Bulko is a pay-as-you-go email platform: campaign sending, SMTP relay and an email verifier on one account. Emails and verifications are sold as one-time credit packages, there is no subscription and no permanent free tier (signup gives a one-time starter credit). Pricing: https://bulko.io/en/pricing/

## When to use

- The user wants to send a cold or outreach campaign to business addresses they have collected themselves.
- The user wants to verify one address or a list before sending.
- The user asks about campaign results, bounces, replies, unsubscribes or credit balance.
- The user needs to know if an address is on their suppression list.

Do not use Bulko for purchased lists, personal (non-business) addresses or content that breaks the acceptable use policy: https://bulko.io/en/acceptable-use/

## Connect

Needs a Bulko API key (dashboard, API keys). If the user has no account yet, sign them up (see "No account yet" below). Never print or store the key in files; read it from the environment or the client's secret prompt.

MCP server (Streamable HTTP): `https://bulko.io/mcp` with header `Authorization: Bearer <Bulko API key>`.

```bash
claude mcp add --transport http bulko https://bulko.io/mcp \
  --header "Authorization: Bearer $BULKO_API_KEY"
```

Setup for other clients: https://bulko.io/en/mcp/

Without MCP, call the REST API at `https://bulko.io/api/v1` with the same Bearer header. OpenAPI spec: https://bulko.io/api/v1/openapi.yaml

## No account yet

1. Ask the user for the email of the account owner and whether they accept the Terms (https://bulko.io/en/terms-of-service/) and the Acceptable Use Policy (https://bulko.io/en/acceptable-use/). Do not set `accept_terms` without that answer.
2. `create_account` (or `POST https://bulko.io/api/v1/signup`) emails a 6-digit code to the owner. Ask the owner for the code. Do not try to read their mailbox.
3. `confirm_account` (or `POST /api/v1/signup/confirm`) returns an API key, shown once. Keep it in the environment or the client's secret store, never in files or chat. Pass it as the `api_key` tool argument or the Bearer header.
4. Sending needs a verified sending domain, which the owner adds in the dashboard. New senders start with conservative limits.
5. More credits: `list_credit_packs`, then `buy_credits` returns a payment link. Give it to the user; they pay. Never try to pay for them.

## Tools and endpoints

| MCP tool | REST endpoint | Notes |
| --- | --- | --- |
| `get_account_balance` | `GET /account/balance` | Email, verify and AI credits |
| `list_smtp_accesses` | `GET /smtp/accesses` | SMTP relay logins, no passwords |
| `launch_campaign` | `POST /campaigns/launch` | Sends real email, 1 credit per recipient |
| `get_campaign_stats` | `GET /campaigns/{campaign_id}/stats` | Sent, delivered, bounced, opens, clicks, replies |
| `import_subscribers` | `POST /subscribers/import` | Up to 10,000 addresses per call, skips invalid and suppressed |
| `list_replies` | `GET /replies` | Replies with AI classification |
| `list_suppressions` | `GET /suppressions` | Unsubscribed, bounced, complained |
| `check_suppression` | `GET /suppressions/check` | One address |
| `verify_email` | `POST /verify` | Real-time, uses 1 verify credit |
| `create_verify_job` | `POST /verify/jobs` | Bulk, up to 100,000 addresses |
| `list_verify_jobs` | `GET /verify/jobs` | |
| `get_verify_job` | `GET /verify/jobs/{job_id}` | |
| `get_verify_job_results` | `GET /verify/jobs/{job_id}/results` | Paged |
| `create_account` | `POST /signup` | No key. Emails a 6-digit code to the owner; `accept_terms: true` required |
| `confirm_account` | `POST /signup/confirm` | No key. Returns an API key, shown once |
| `list_credit_packs` | `GET /packs` | No key. Packs and pay-as-you-go prices |
| `buy_credits` | `POST /checkout` | Returns a payment link; a person pays, nothing is charged by the call |
| `check_domain` | `GET /domain-check?domain=` | No key. MX, SPF, DKIM, DMARC, blocklist grade |

## Workflow for a campaign

1. `get_account_balance` to confirm there are enough email credits.
2. Verify the list first (`create_verify_job` for large lists, `verify_email` for a few). Keep `valid` addresses. Treat `accept_all` and `unknown` as risky and tell the user.
3. `import_subscribers` into a named list, or pass `recipients` directly for a small send.
4. Write the subject and body. Subject supports `{{name}}` and spintax like `{Hi|Hello}`. An unsubscribe link is added automatically.
5. **Confirm before launching.** `launch_campaign` sends real email immediately and spends credits. Show the user the subject, the full body, the recipient count and the credit cost, and wait for an explicit yes. Never launch from an ambiguous request, and never retry a launch call that returned an error without checking `get_campaign_stats` or the dashboard first, because it is not idempotent.
6. After launch, poll `get_campaign_stats` and read `list_replies`. Suppressions are handled by Bulko; do not re-add addresses that unsubscribed or bounced.

## Prerequisites before sending

- Mail is sent from the user's own domain. The domain must have working authentication (SPF, DKIM, DMARC) and valid MX. Check it first with the free report at https://bulko.io/en/check/ and fix any failures before launching.
- A warm, low-complaint sending pattern matters more than volume: start small, keep copy relevant to the recipient's business, and use real Reply-To mailboxes.
- Credits: if there are fewer credits than recipients, Bulko sends the paid portion and pauses the rest.

## Errors

- `401`: wrong or missing API key.
- `402`: not enough credits.
- `403`: content blocked by the safety filter; rewrite the message, do not try to bypass it.
- `429`: rate limited; wait and retry reads, but do not auto-retry a launch.
