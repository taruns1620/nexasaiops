# Nexas AI Ops

A self-hosted, reusable copy of the Nexas Instagram operations workflow: a private dashboard, incoming DM history, AI replies, human takeover, image post previews, per-post approval, and independent pause controls.

Install it for **your own Instagram professional account and Meta app**. This repository contains source code and configuration examples. It has no connection to the author's live dashboard, accounts, messages, credentials, or schedules.

## What you can do

| Feature | Behavior |
| --- | --- |
| Instagram inbox | Receive signed Meta webhooks; keep conversation history in your SQLite database |
| AI replies | Reply to eligible incoming text enquiries using your chosen text-only Chat Completions provider |
| Human takeover | Pause AI for one conversation; reply using Instagram itself; release it when ready |
| Master controls | Pause or resume DM replies and publishing independently in Overview |
| Publishing | Create a JPEG + caption draft, review a private Telegram preview, then allow or deny that exact version |
| Scheduling | Set a timezone-aware earliest publication time; posting still requires valid approval and an active master control |
| Recovery | Keep uncertain sends blocked; never blindly repeat an ambiguous post or reply |
| Setup and usage | Show saved credential presence, backend health, and measured model usage |

This version publishes **single-image JPEG feed posts**. It does not generate images, run a marketing research agent, send cold DMs, implement Facebook/Unified Login, or provide a multi-customer SaaS. The Leads tab is a read-only placeholder; it does not implement a CRM. A dedicated Telegram bot is required for per-post approval. AI API usage and hosting may incur charges from your providers.

## Requirements

- A Linux server with Docker Engine and Docker Compose, a domain/subdomain, and HTTPS. Windows users can run the same Linux containers through Docker Desktop/WSL2.
- Your own Instagram Business or Creator account and a Meta developer app configured for **Instagram API with Instagram Login**.
- A separate Telegram bot for post reviews, plus your numeric Telegram user ID.
- An optional text-only OpenAI-compatible AI endpoint, model, and credentials for automated replies.

Use one installation and one database per Instagram account. Keep the original deployment separate.

## 1. Download and configure

```bash
git clone https://github.com/taruns1620/nexasaiops.git
cd nexasaiops
cp .env.example .env
chmod 600 .env
```

On Windows PowerShell, use `Copy-Item .env.example .env`. Edit `.env` privately on the machine running Docker.

| Setting | Your value |
| --- | --- |
| `PUBLIC_URL` | Exact public origin, such as `https://social.example.com`, without a trailing slash |
| `NEXAS_ALLOWED_ORIGINS` | Same exact HTTPS origin; comma-separated exact origins if hosting the frontend separately |
| `INSTAGRAM_USERNAME` | Professional account username, without `@` |
| `INSTAGRAM_ACCOUNT_ID` | Instagram Login account ID returned for your token; do not substitute a Facebook Page ID or connector profile ID |
| `META_PARENT_APP_ID` | Your parent Meta app ID, if shown separately |
| `INSTAGRAM_APP_ID` | Your Instagram Login app ID from the Instagram product settings |
| `META_APP_SECRET` | Matching Instagram Login app secret used for webhook signatures |
| `INSTAGRAM_ACCESS_TOKEN` | Your account's Instagram User access token with the required permissions |
| `META_VERIFY_TOKEN` | A random webhook verification string you create; blank lets `init` generate one |
| `META_GRAPH_VERSION` | Supported Graph API version selected for your app; default `v27.0` |
| `TELEGRAM_BOT_TOKEN` | Token from BotFather for a fresh dedicated bot |
| `TELEGRAM_BOT_USERNAME` | That bot's username, without `@` |
| `TELEGRAM_OWNER_ID` | Your numeric Telegram user ID; only this private chat can approve posts or request login codes |
| `AI_BASE_URL`, `AI_MODEL`, `AI_API_KEY` | Your text-only Chat Completions endpoint, selected model, and API key |
| `BUSINESS_GUIDE` | Your approved services, tone, answers, and handoff policy; never put credentials here |

Keep `NEXAS_DATA_DIR=/app/data` and `NEXAS_WORKSPACE_DIR=/app/workspace` for the included Compose deployment. Never put secrets in `NEXT_PUBLIC_*` variables. The static frontend uses `/api` on the same origin by default; an independently hosted frontend can set `NEXT_PUBLIC_API_BASE` at build time.

## 2. Build and initialize

```bash
docker compose build
docker compose run --rm app python control/manage.py init
docker compose up -d
docker compose ps
curl http://127.0.0.1:8789/api/health
```

`init` creates a fresh database and private `meta.env` in the data volume. It never imports the author's data. Both posting and replies start **paused**. Do not run `init` again over an existing installation.

The application binds to `127.0.0.1:8789` on the host. Put your existing HTTPS reverse proxy in front of it. For example, an Nginx location inside your domain's TLS server block:

```nginx
location / {
    proxy_pass http://127.0.0.1:8789;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    access_log off;
}
```

Configure your certificate with your normal reverse proxy tooling. Keep request-body logging and webhook query logging disabled; verification challenges contain a token. Do not expose Docker's administrative socket or API. Run a single application worker and a single polling process per Telegram token.

## 3. Create and connect your Meta app

Meta's screen labels and available access levels can change. Use the current official setup pages linked below and select the Instagram Login flow throughout.

1. Open [Meta for Developers](https://developers.facebook.com/apps/) and create or select an app that you own. Add the Instagram product/use case and choose **API setup with Instagram login**.
2. Add the professional Instagram account you will manage. If testing in development mode, add the necessary app/tester roles and accept the account's tester invitation where Meta requests it.
3. In the Instagram product settings, record the Instagram App ID and matching Instagram App Secret. A separately displayed parent Meta App ID can be different. Enter these identifiers and secret in `.env` before initialization, or use the authenticated dashboard for replacement secrets afterward.
4. Request `instagram_business_basic`, `instagram_business_content_publish`, and `instagram_business_manage_messages`. Comments permissions are not required by this app's current features. Use a supported Graph API version.
5. Generate an account token using Meta's account/token setup flow for your own app-role account. If Meta requires Business Login, complete its official authorization and server-side token exchange steps. Exchange/refresh tokens according to Meta's instructions. This application uses **manual token provisioning**; it does not implement an OAuth callback, a one-click Connect button, or automatic token refresh. Do not configure a fictional OAuth callback for this app.
6. Ensure Instagram allows connected tools to access messages. Locate this under Instagram's message/connected-tools settings if presented for your account.
7. Run the read-only account check:

   ```bash
   docker compose exec app python control/manage.py verify-account
   docker compose restart app
   ```

   The check verifies that the token's username and account ID match your configured destination. It enables signed webhook intake, while sending stays paused. It does not prove that Meta has delivered a webhook or that the app secret is correct.

8. Configure the Instagram webhook callback as **`https://YOUR-DOMAIN/api/webhook`**. Use your `META_VERIFY_TOKEN`. If `init` generated it, retrieve it only in your own private interactive terminal:

   ```bash
   docker compose exec app python control/webhook_operator.py --show-verification-token
   ```

9. Complete Meta's callback verification, select the **`messages`** field, and subscribe the account to your app as required by Meta's setup screen/API. A successful challenge alone does not prove an account subscription or real message delivery.
10. From a consenting test account, send a new DM to the professional account. Confirm the exact message appears in the dashboard. Test an invalid signature separately with offline tests; it must be rejected. No reply should send while paused.
11. To serve accounts belonging to other people, complete Meta's required Advanced Access, app review, business verification, privacy policy, and data-deletion requirements for your app. Installing this repository does not grant those permissions. Each self-hosted installation should use its own app and account credentials.

See [Meta's Business Login guide](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login), [content publishing guide](https://developers.facebook.com/documentation/instagram-platform/content-publishing), and [official Instagram API collection](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api). These are external requirements; copying this code does not bypass them.

## 4. Sign in to your dashboard

Open your HTTPS domain. Generate a five-minute, single-use owner code in your private terminal:

```bash
docker compose exec app python control/manage.py login
```

Alternatively, open a private chat with your configured Telegram bot, press Start, and send `/login`. Paste the code into the dashboard. Sessions expire after an hour; signing out revokes the session. There is no shared default dashboard password.

## 5. Configure and test AI replies

1. Write your own `BUSINESS_GUIDE`. Include services, qualification questions, facts the assistant may state, and when to escalate. Keep claims and prices current.
2. Configure the AI endpoint, model, and key in `.env`, then recreate the service with `docker compose up -d --force-recreate` after environment changes. Use a text-only endpoint without shell, messaging, browsing, or other external tools. The app sends recent conversation text to this provider, so choose a provider suitable for your customers' data.
3. Preview a reply without sending it to Instagram:

   ```bash
   docker compose exec app python control/manage.py preview-reply --text "What services do you offer?"
   ```

4. After a real signed inbound DM has arrived and you have reviewed the policy/drafts, configure replies:

   ```bash
   docker compose exec app python control/manage.py enable-replies --after-review
   docker compose restart app
   ```

5. In **Overview**, explicitly resume DMs. Send a fresh test DM and verify the reply in Instagram. Only messages arriving after activation are queued. If the reply or readback is uncertain, the app holds it for review rather than sending again.
6. Test **Pause DMs**, a conversation's **Take over**, and **Release to automation**. During takeover, send human replies in Instagram's native inbox. The dashboard does not send manual DMs.

The implementation uses a conservative 24-hour response window from the inbound message and processes incoming text enquiries. Unsupported attachments require human handling. Meta permissions, account restrictions, and messaging rules still apply. For an emergency stop, pause DMs in Overview; to disable configuration entirely, run `manage.py disable-replies` and restart.

## 6. Prepare, approve, and schedule a post

Prepare your own image and UTF-8 caption file. JPEG feed constraints are validated; some inputs can be normalized to an RGB JPEG before approval. Review the normalized image, because **those exact bytes** are published. This edition does not generate a graphic for you.

```bash
docker compose cp ./post.jpg app:/app/workspace/post.jpg
docker compose cp ./caption.txt app:/app/workspace/caption.txt
docker compose exec app python control/manage.py draft --image /app/workspace/post.jpg --caption-file /app/workspace/caption.txt --not-before "2026-12-25T09:00:00+05:30"
```

Choose your own future ISO timestamp with an explicit timezone offset, or omit `--not-before` for an unscheduled draft. Note the returned item ID and version, then send its private preview:

```bash
docker compose exec app python control/manage.py preview --item YOUR_ITEM_ID --version 1
```

In your configured private Telegram chat, review both the image and full caption, then press **Allow & post** or **Deny**. Each exact version needs its own approval; changing the image or caption invalidates earlier approval. The dashboard's Posting queue shows the draft, status, and confirmed permalink.

Approval expires after 24 hours. Schedule close enough that approval is still valid when the time arrives. If publishing is paused, valid approval is saved and waits. Resume publishing in **Overview** only when ready. The worker publishes after the scheduled time if the approval remains valid. It does not release an old imported schedule or retry an uncertain send.

Approved media is briefly available through a signed, expiring JPEG URL so Meta can fetch it. Unapproved previews remain private. If a post becomes uncertain, check Instagram before taking any new action. If a durable media ID exists, `manage.py reconcile --item YOUR_ITEM_ID --version 1` performs readback; a lost publish response without a media ID requires manual operator investigation.

## Updates, credentials, and backups

- Saved Meta replacement secrets live in the private data volume. Saving through Integrations pauses both controls. Re-run `verify-account` and restart after credential changes; confirm a real inbound event before resuming.
- Tokens can expire or be revoked. Refresh or regenerate them using Meta's current instructions, save replacements, and verify again. Automatic token renewal is not included.
- Pause both controls, stop the service, and back up the data volume securely. Retain the database, private configuration, and signing key together. Never commit a backup or publish it as a GitHub issue attachment.
- After restoring, keep both controls paused and reconcile recent account activity before resuming. Never run two restored copies against the same account.
- To update source: back up first, pull your reviewed changes, rebuild, and recreate the service. Review release changes before enabling automation.

## Troubleshooting

| Problem | Check |
| --- | --- |
| Dashboard unavailable | `docker compose ps`, `docker compose logs --tail 60 app`, HTTPS certificate, DNS, and proxy destination |
| Owner login fails | Generate a fresh code; check expiry, clock, and failed-login rate limiting |
| Wrong account/token | Match the Instagram Login account ID and username; do not mix login flows or token types |
| Challenge fails | Exact `/api/webhook` callback, generated verify token, and a publicly reachable HTTPS endpoint |
| Challenge works, no DMs | `messages` subscription, account-level app subscription, connected-tools access, app/tester roles and required access level |
| DMs arrive but no reply | Activation cutoff, master pause, takeover, AI configuration, response window, and integration blockers |
| Post stays queued | Telegram approval, approval expiry, scheduled offset, master pause, and worker health |
| Preview fails | Dedicated bot identity, owner private chat, Start sent to bot, image format/size, and Telegram connectivity; inspect before retrying delivery |
| Uncertain result | Verify in Instagram first; never automatically create another post or resend a reply |

## Development and checks

Node.js 24 and Python 3.13 are the intended runtimes. Production workers use Linux file locks and Unix sockets. Run the complete backend suite on Linux or inside Docker.

```bash
python -m pip install -r requirements.txt
python tools/test_backend.py
cd dashboard
npm ci
npm run lint
npm test
npm run build
```

The tests use synthetic account IDs and mocked transports. They do not prove Meta app review, real webhook delivery, token validity, live publishing, or AI provider authorization. Validate those in your own test account before launch.

Licensed under [MIT](../LICENSE). See [SECURITY.md](../SECURITY.md) before reporting an issue.
