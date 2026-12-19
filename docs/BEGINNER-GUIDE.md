# Start here: your first installation

You do not need to write application code. You will make your own accounts, fill in settings, and copy commands. Do one step at a time. Each **Check** tells you whether you can move on.

## 1. Understand five words

| Word | Simple meaning |
| --- | --- |
| Dashboard | The private web page where you control the app |
| Server or VPS | A rented computer that stays on when your laptop is off |
| Terminal | A box where you paste a command and press Enter |
| Token or secret | A special key that gives the app access; keep it private |
| Webhook | The address where Instagram delivers a new-message notification |

**Your app has its own settings and data. Downloading this project does not connect you to the author's account.**

## 2. Get your supplies ready

- Your Instagram account must be **Business** or **Creator**. In Instagram's settings, look for account type/professional account options. Meta can change the wording.
- You need your own Meta developer account and app: [open Meta for Developers](https://developers.facebook.com/apps/).
- You need a Linux VPS with **Docker Engine** and **Docker Compose** installed. Your hosting provider can help. If Docker is missing, use the [official Ubuntu installation guide](https://docs.docker.com/engine/install/ubuntu/) for your server's supported Ubuntu version.
- You need a domain/subdomain, for example `social.yourbusiness.com`.
- You need Telegram for private post approval.
- For AI replies, you need a text-only Chat Completions provider, a model name, and an API key. Your provider explains its price. You can leave AI unconfigured while setting up the dashboard.

For your first installation, use a fresh server. If your server already runs websites, have your hosting helper connect the existing HTTPS proxy. Do not reinstall the server or stop your other websites to follow this guide.

**Check:** You can open your server's terminal. For Hostinger, open your VPS, choose **Manage**, then **Web Console**. Other providers have similar consoles. The remaining installation commands go in this **server terminal**, not into Instagram, Telegram, or the browser's address bar.

## 3. Download the project to the server

Paste these lines into the server terminal:

```bash
git clone https://github.com/taruns1620/nexasaiops.git
cd nexasaiops
```

The first line downloads the project. The second line moves into its folder. The public download does not need the author's GitHub password.

If the terminal says `git: command not found`, ask your hosting helper to install Git. If it says the folder already exists, go into the existing folder rather than deleting it.

Now check Docker:

```bash
docker --version
docker compose version
```

**Check:** Both commands show version numbers. If either fails, finish the Docker setup before going further.

## 4. Point your web address at the server

In the company where you manage your domain, open **DNS records**. Add an **A record** for your chosen new subdomain, pointing to **your server's public IPv4 address**. For example, name `social` creates `social.yourbusiness.com`.

Use your own domain and server address. Keep existing email and website records unchanged. DNS can take time to update. Your hosting helper can confirm that the address points to the right server.

**Check:** You know the exact address you will use, such as `https://social.yourbusiness.com`. You will put this same address into the settings below.

## 5. Prepare your Instagram connection in Meta

1. Open [Meta for Developers](https://developers.facebook.com/apps/) in your browser. Sign in with your own account.
2. Create or choose an app. Add the Instagram product/use case and select the setup using **Instagram Login**. This project uses that flow.
3. Add your professional Instagram account. If Meta shows a tester invitation, accept it with the invited account. Development-mode testing needs the correct app/account roles.
4. Find the **Instagram App ID** and matching **Instagram App Secret** in the Instagram product settings. Meta may show a separate parent Meta App ID. Keep the names straight: a parent ID, Instagram app ID, and Instagram account ID can be different numbers.
5. Enable/request these permissions where Meta presents them:
   - `instagram_business_basic`
   - `instagram_business_content_publish`
   - `instagram_business_manage_messages`
6. Use Meta's token setup for your own app-role Instagram account to create an **Instagram User access token**. If Meta asks for its Business Login authorization flow, follow the [official login instructions](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-instagram-login/business-login). This app does not provide its own one-click OAuth login page.
7. Record the Instagram account ID returned for that token and the account username. Do not use a Facebook Page ID in its place.
8. If Instagram shows an option for connected tools to access messages, turn that account option on.

Keep these values privately. Do not send them to a public GitHub issue or put them in a screenshot.

**Check:** You have your own app IDs, app secret, Instagram username/account ID, and Instagram User access token. A Facebook Page token or a token from a different login flow will not work here.

Meta decides whether an app can access each account. Serving accounts you do not own/manage can require Advanced Access, app review, business verification, privacy information, and deletion instructions. This repository cannot approve your app for you.

## 6. Make a private Telegram helper

1. In Telegram, open the official [BotFather](https://t.me/BotFather).
2. Send `/newbot` and follow its questions.
3. Save the bot's token privately. Save its username without `@`.
4. Open a private chat with your new bot and press **Start**.
5. Obtain **your numeric Telegram user ID**, using a trusted account-information method. This is a number, not your `@username` and not the bot's ID. A hosting helper can help you identify it without sharing the bot token.

Use a new bot only for this installation. It must not already be connected to another polling program or webhook.

**Check:** You have the bot token, bot username, and your own numeric user ID. Only your private chat will be allowed to approve posts.

## 7. Fill in your settings file

Return to the **server terminal**, inside the `nexasaiops` folder. Paste:

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

This opens a settings file. Use the arrow keys to move. Replace the example text **after the `=` sign**. Keep the names before `=` unchanged. Do not copy these examples as real account IDs or secrets.

| Line name | What you put after `=` |
| --- | --- |
| `PUBLIC_URL` | Your full address, such as `https://social.yourbusiness.com` |
| `NEXAS_ALLOWED_ORIGINS` | The same full address, with no slash at the end |
| `BRAND_NAME` | Your business name |
| `INSTAGRAM_USERNAME` | Your Instagram username, without `@` |
| `INSTAGRAM_ACCOUNT_ID` | Your token's Instagram account ID |
| `META_PARENT_APP_ID` | Your parent Meta app ID, if Meta shows a separate one |
| `INSTAGRAM_APP_ID` | Your Instagram Login app ID |
| `META_APP_SECRET` | The matching Instagram Login app secret |
| `INSTAGRAM_ACCESS_TOKEN` | Your Instagram User access token |
| `META_VERIFY_TOKEN` | You may leave this blank; the installer will make a random one |
| `TELEGRAM_BOT_TOKEN` | Your new bot's token |
| `TELEGRAM_BOT_USERNAME` | Your new bot's username, without `@` |
| `TELEGRAM_OWNER_ID` | Your numeric Telegram user ID |
| `AI_BASE_URL` | Your AI provider's Chat Completions base address; the example is for the OpenAI API |
| `AI_MODEL` | A model name your provider actually offers to your account |
| `AI_API_KEY` | Your key for that provider |
| `BUSINESS_GUIDE` | One line describing what your business offers, the facts AI may use, and when a person should take over |

Leave `INSTAGRAM_LOGIN_FLOW=instagram`, the two `/app/...` directory settings, and the example Graph API version unless you have a reason to change them. Your Meta app must support the chosen API version.

Example business guide: `We sell handmade notebooks. Ask what size the customer wants. Ask a human about prices, complaints, refunds, or delivery promises.` Use facts about your own business. Never put passwords into this guide.

In Nano, press **Ctrl+O**, then **Enter** to save. Press **Ctrl+X** to close the editor.

**Check:** Your file is named `.env`. It contains your values. It is stored privately on the server. It is not uploaded to GitHub.

## 8. Build the app and add HTTPS

### If this is a fresh server with no other websites

The optional Caddy helper can arrange HTTPS for your configured address. Your domain must already point to the server. Ports **80 and 443** must be reachable and unused by another web server.

Paste:

```bash
cp compose.https.yaml compose.override.yaml
docker compose config --quiet
docker compose build
docker compose run --rm app python control/manage.py init
docker compose up -d
```

`config --quiet` should finish without an error. Building can take several minutes. `init` creates an empty private database and keeps automation paused. `up -d` starts the app and HTTPS helper in the background.

### If your server already runs websites

Do not copy the HTTPS override above. Ask your helper to point your existing HTTPS proxy to `127.0.0.1:8789`, using [the existing-proxy instructions](ADVANCED-SETUP.md#2-build-and-initialize). Then use the same build/init/start commands, without the `cp compose.https.yaml` line.

### Check the result

```bash
docker compose ps
```

**Check:** The app is running. Open your configured HTTPS address in a browser. You should see the owner sign-in page. If a browser shows a certificate/security error, fix DNS/HTTPS before entering credentials.

Run `init` once for a new installation. Do not run it again to update an existing account.

## 9. Sign in

In your private Telegram bot chat, send:

```text
/login
```

The bot sends a short-lived login code. Put it in your dashboard's sign-in box. Use it within five minutes and only once.

If the bot is not set up yet, create a code in your private **server terminal**:

```bash
docker compose exec app python control/manage.py login
```

**Check:** You can see **Overview**. Both DMs and posting should say paused. A login code is for your dashboard; it is not your Meta token.

## 10. Check the Instagram account and message delivery

In the server terminal:

```bash
docker compose exec app python control/manage.py verify-account
docker compose restart app
```

The first command checks that the token belongs to the username/account you entered. If it is blocked, check those settings before continuing. This check does not send a DM or publish a post.

Now return to Meta's Instagram webhook settings:

1. Enter `https://YOUR-DOMAIN/api/webhook` as the callback. Replace `YOUR-DOMAIN` with your real domain.
2. Enter the same verify token stored by your app. If `init` created one, run this in your own private interactive server terminal:

   ```bash
   docker compose exec app python control/webhook_operator.py --show-verification-token
   ```

3. Copy the token only into Meta's verify-token box.
4. Save/verify the callback and enable the **messages** field. Complete the account's app subscription if Meta asks for it.
5. From another consenting Instagram account, send a new message to your professional account.
6. Open **Instagram Inbox** in your dashboard.

**Check:** You see that real incoming message. AI should still be paused. Passing Meta's callback check by itself is not enough; you need to see an actual new message.

## 11. Try an AI reply before turning it on

In the server terminal:

```bash
docker compose exec app python control/manage.py preview-reply --text "What do you sell?"
```

This asks your configured model for a sample. It does **not** send the answer to Instagram. Read it. Fix your `BUSINESS_GUIDE` if it says something wrong. Model requests can use your provider's paid allowance.

When you are happy with the policy and sample:

```bash
docker compose exec app python control/manage.py enable-replies --after-review
docker compose restart app
```

In **Overview**, choose **Resume DMs**. Send a **fresh** test message from your other account and check the answer in Instagram. Earlier messages are not automatically replayed.

**Check:** One correct reply reaches the test account. Test **Pause DMs** too: a new incoming message must not get an AI reply while paused. Test takeover using the everyday-use guide.

## 12. Try one image post

Follow [Your first post in the everyday-use guide](EVERYDAY-USE.md#your-first-post). You will provide a picture and caption, review the exact preview in Telegram, and approve it. The app does not make your picture for you.

**Check:** One approved post appears in Instagram and its confirmed link appears in **Posting queue**. Keep routine publishing paused until this works.

## If something goes wrong

Stop at the step that failed. Copy the **error message**, with tokens and passwords removed. Do not repeat a post or DM when you are unsure whether it already went out.

For technical detail, use [Advanced setup](ADVANCED-SETUP.md). For daily buttons and fixes, use [Everyday use](EVERYDAY-USE.md). External setup references: [Meta's official Instagram collection](https://www.postman.com/meta/instagram/documentation/6yqw8pt/instagram-api), [Telegram BotFather](https://core.telegram.org/bots/features#botfather), and [Caddy's Docker guide](https://caddyserver.com/docs/running#docker-compose).
