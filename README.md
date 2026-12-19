# Nexas AI Ops

Manage Instagram messages and image posts from your own private dashboard.

**New to coding? Start with the [picture-free, step-by-step beginner guide](docs/BEGINNER-GUIDE.md).** It explains what to click, where to paste each command, what to replace, and what you should see next.

This is a separate, self-hosted copy of the Nexas workflow. You connect **your own Instagram account, Meta app, Telegram bot, and AI provider**. The author's live dashboard, passwords, customer messages, and schedules are not included.

## What it does, in simple words

| You want to… | What to use |
| --- | --- |
| See incoming Instagram messages | **Instagram Inbox** |
| Let AI answer new customer questions | Set up AI replies, then **Resume DMs** |
| Stop AI from replying to everyone | **Pause DMs** |
| Answer one person yourself | Open that conversation, choose **Take over**, then reply in Instagram |
| Let AI handle that person again | **Release to automation** |
| Prepare an Instagram image post | Create a draft, then review its Telegram preview |
| Allow or reject one exact post | **Allow & post** or **Deny** in Telegram |
| Stop all scheduled/approved posts | **Pause posting** |
| Let valid approved posts go out | **Resume posting** |

Both replies and posts start **paused**. Nothing is published just because you install the app or enter your keys.

## Before you begin

You need a computer, an Instagram Business or Creator account, a Meta developer app, a Telegram account, and an always-on Linux server with Docker. You also need a website address such as `social.yourbusiness.com` with HTTPS.

Hosting/domain services and AI providers may charge you. You do not need to edit the program's code, but you do need to create your accounts and give Meta the permissions it requests. Ask your hosting provider for help with the server or domain if those are new to you.

## Follow these guides in order

1. **[Beginner guide — complete first installation](docs/BEGINNER-GUIDE.md)**: words explained, server, Meta, Telegram, settings, first login, first reply, first post.
2. **[Everyday use — the buttons and commands](docs/EVERYDAY-USE.md)**: pause, resume, human replies, draft approval, scheduling, and common fixes.
3. **[Advanced setup](docs/ADVANCED-SETUP.md)**: full setting descriptions, an existing HTTPS proxy, developer commands, limitations, and backups.
4. **[Launch checklist](docs/DEPLOYMENT-CHECKLIST.md)**: check each item before using a real business account unattended.

## Quick setup for experienced users

Run these on your Linux server, in a new folder:

```bash
git clone https://github.com/taruns1620/nexasaiops.git
cd nexasaiops
cp .env.example .env
nano .env
```

Fill in your own settings, then:

```bash
docker compose build
docker compose run --rm app python control/manage.py init
docker compose up -d
```

Add HTTPS using your existing proxy, or use the optional fresh-server HTTPS steps in the beginner guide. Continue with account verification and webhook testing in that guide. Installing alone does not connect Instagram.

## What this version includes

Single-image JPEG feed posts; private previews and exact-post approval in Telegram; a timezone-aware earliest posting time; incoming text DM replies; per-person takeover; separate master pause controls; and measured AI usage.

This version does not create image artwork, generate Reels, send cold DMs, provide a full CRM, refresh Meta tokens automatically, or offer a one-click Instagram login. Its Meta setup uses manually provisioned credentials. Meta approval and messaging rules still apply. The Leads screen is a read-only placeholder.

## For developers

The dashboard uses Next.js. The backend uses FastAPI and SQLite. Production runs in a Linux Docker container. Tests use made-up account IDs and fake network responses; they never prove that your real Meta account is connected.

See [the development commands](docs/ADVANCED-SETUP.md#development-and-checks), [contributing](CONTRIBUTING.md), and [security](SECURITY.md).

MIT licensed. Anyone can use and adapt this code under the [license](LICENSE).
