# Security and deployment notes

## Secrets

- Keep `.env` local. It is ignored by Git; Vercel secrets belong in Project Settings → Environment Variables.
- Never include `BOT_TOKEN` or `TELEGRAM_WEBHOOK_SECRET` in source, issues, screenshots, test output, or logs.
- The webhook requires Telegram's `X-Telegram-Bot-Api-Secret-Token` header and compares it with `hmac.compare_digest`.
- Do not paste secret values into terminal commands that may be saved in shell history.

## Access control and data

- Menu, subject, table, and content handlers share the membership check.
- A Telegram membership API failure is not treated as proof that the user is a non-member.
- Only positive membership results are cached, for a bounded TTL and bounded cache size.
- Webhook duplicate suppression is in-memory and best-effort per warm function instance. It is not persistent and cannot guarantee cross-instance exactly-once processing.
- Message IDs are retained from the original mappings. The validator cannot confirm that a post still exists in Telegram without a safe live check.

## Safe release procedure

1. Run the local mock suite and inspect the performance/metrics reports.
2. Configure a Vercel Preview with a separate test bot and test-channel permissions.
3. Check Telegram connectivity and content forwarding on Preview.
4. Get explicit approval before setting the original bot's production webhook or making a production deployment.
5. Preserve the last working deployment and revert the Vercel deployment if the new one fails. Do not run long polling alongside the production webhook.

No production bot API call, webhook change, or deployment was performed during this refactor.
