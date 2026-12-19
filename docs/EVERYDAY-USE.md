# Everyday use

Use this after completing the [beginner setup](BEGINNER-GUIDE.md). Your dashboard is your own HTTPS address. For server commands, open your server terminal and enter the project folder first:

```bash
cd ~/nexasaiops
```

That path assumes you downloaded it into your server user's home folder as in the beginner guide. If you chose another location, use that location.

## The important buttons

| Button | What happens |
| --- | --- |
| **Pause DMs** | AI stops sending replies to everyone; incoming history can still arrive |
| **Resume DMs** | New eligible incoming enquiries can receive AI replies if setup is healthy |
| **Take over** | AI stops replying to this one conversation |
| **Release to automation** | This conversation returns to AI control, subject to the master pause and message window |
| **Pause posting** | No further approved post is allowed to begin publication |
| **Resume posting** | Valid approved posts can publish after their scheduled time |
| Telegram **Allow & post** | Saves approval for exactly the picture and caption you reviewed |
| Telegram **Deny** | Rejects that exact version |

Pause affects work that has not yet been sent. It cannot undo a post or reply already sent to Instagram. A post that is already in flight may need checking in Instagram.

## Answer a customer yourself

1. Open **Instagram Inbox** in your dashboard.
2. Select the person's conversation.
3. Choose **Take over**.
4. Open Instagram itself and reply there.
5. When finished, choose **Release to automation** if you want AI to handle future messages.

The dashboard shows history but does not send your manually typed replies. Takeover stops only that conversation. **Pause DMs** stops automated replies to everyone.

## Your first post

The app needs a picture and a caption from you. The picture is what people see; the caption is the text below it. This version does not generate artwork or Reels.

### A. Make two files on your computer

1. Save the picture as **`post.jpg`** in your Windows **Downloads** folder. Use a real JPEG; changing a `.png` filename to `.jpg` does not convert the picture.
2. Open Notepad. Type your caption. Save it as **`caption.txt`** in Downloads using UTF-8 text. Check the names carefully; avoid `caption.txt.txt`.
3. A simple starting image size is **1080 × 1350 pixels**. The program checks the image before approval and may normalize supported inputs. Always inspect its final preview.

### B. Send the files to your server

First, in the **server terminal**, make a private holding folder:

```bash
mkdir -p ~/nexas-input
chmod 700 ~/nexas-input
```

Now open **PowerShell on your Windows computer**. In the next command, replace `YOUR_SERVER_USER` and `YOUR_SERVER_IP` with your own server login name and address. Your provider tells you these; the username is often `root` on a VPS. Keep `@` between them.

```powershell
scp "$env:USERPROFILE\Downloads\post.jpg" "$env:USERPROFILE\Downloads\caption.txt" YOUR_SERVER_USER@YOUR_SERVER_IP:nexas-input/
```

Enter your server password if asked. No letters or dots may appear as you type; that is normal. If you use an SSH key instead, use your provider's usual SSH-key login method.

**Check:** Both files reach 100%. These are your server credentials, not your Instagram or GitHub password.

### C. Put the files into the app

Return to the **server terminal**, inside the `nexasaiops` project folder:

```bash
docker compose cp "$HOME/nexas-input/post.jpg" app:/app/workspace/post.jpg
docker compose cp "$HOME/nexas-input/caption.txt" app:/app/workspace/caption.txt
docker compose exec app python control/manage.py draft --image /app/workspace/post.jpg --caption-file /app/workspace/caption.txt
```

**Check:** The command prints an **item ID** and **version**. Think of the item ID as this post's receipt number. Keep it for the next step. Creating a draft does not publish it.

### D. Send yourself the preview

Replace `YOUR_ITEM_ID` with the real item ID the previous command printed:

```bash
docker compose exec app python control/manage.py preview --item YOUR_ITEM_ID --version 1
```

**Check:** Your private Telegram chat receives the image and the full caption. Read both. Make sure it is the correct business account.

If preview delivery reports an error, inspect Telegram and the dashboard before trying again. A timeout does not always mean nothing was delivered.

### E. Approve or reject it

In Telegram, choose **Allow & post** to approve, or **Deny** to reject. Each image/caption version needs its own approval. If you change a picture or caption, create a new draft and review a new preview.

If master posting is paused, approval is saved and waits. To let valid approved posts go out, open the dashboard's **Overview** and choose **Resume posting**.

**Check:** In **Posting queue**, the post becomes published and gets a confirmed Instagram link. Open the link and inspect the actual post. For your first test, pause posting again afterward.

An approval lasts 24 hours. Expired or denied approvals do not publish. When an outcome is uncertain, inspect Instagram first; do not make a duplicate post just because a screen is slow.

## Schedule a post for later

Use the same upload steps, but add `--not-before` when creating the draft. Here is an **example**, not today's date:

```bash
docker compose exec app python control/manage.py draft --image /app/workspace/post.jpg --caption-file /app/workspace/caption.txt --not-before "2027-01-10T09:00:00+05:30"
```

This example means **10 January 2027, at 9:00 in the morning, at UTC+05:30**. Replace it with your own future date and correct time-zone offset. `T` separates the date and time. Use 24-hour time: 18:00 means 6 PM.

This sets the **earliest** time for one post; it does not create a repeating daily schedule. Send the private preview and approve it as usual. At the chosen time, the post can publish only if master posting is active and approval is still valid. Review it close enough to the scheduled time that its 24-hour approval has not expired.

## Change what the AI knows

In the server terminal:

```bash
nano .env
```

Edit only the `BUSINESS_GUIDE` value. Keep it on one line. Say what the business actually offers, what facts the assistant may use, and which questions need a person.

Save with **Ctrl+O → Enter**, then close with **Ctrl+X**. Apply environment changes:

```bash
docker compose up -d --force-recreate app
docker compose exec app python control/manage.py preview-reply --text "What services do you offer?"
```

Read the sample before using live replies again. Recreating the app preserves its data volume. Use **Pause DMs** while reviewing changes.

If you replace Meta credentials, save them through **Integrations**, re-run the account check, restart the app, and test a real incoming message before resuming. Existing installation credentials live in the private data volume; changing an old `.env` token alone does not replace the saved Meta configuration.

## Login stopped working

In your private Telegram chat, send `/login` for a new code. Or use the server terminal:

```bash
docker compose exec app python control/manage.py login
```

Use the code within five minutes. A code works once. Dashboard sessions expire after an hour. If you made too many wrong attempts, wait for the login rate limit to clear.

## Make a private backup

A backup is a spare copy of the messages, settings, images, and keys needed to restore your installation.

1. In the dashboard, **pause DMs and posting**.
2. In the server terminal, inside your project folder, run:

```bash
mkdir -p backups
chmod 700 backups
docker compose stop app
docker compose run --rm --no-deps --user root -v "$PWD/backups:/backup" -v "$PWD/.env:/installation.env:ro" app python -c "import tarfile,datetime; p='/backup/nexas-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.tar.gz'; t=tarfile.open(p,'w:gz'); t.add('/app/data',arcname='data'); t.add('/app/workspace',arcname='workspace'); t.add('/installation.env',arcname='.env'); t.close(); print(p)"
docker compose start app
```

3. Check that a new `.tar.gz` file exists in `backups`. Copy it to private protected storage outside the server.
4. Keep automation paused until you are ready to resume it deliberately.

**This backup contains private messages and secret keys. It is not encrypted by this command.** Do not upload it to your public repository. For restoration, use a separate test installation with a helper before replacing any working data. A restored copy must remain paused while you compare its records with recent Instagram activity.

## Something is not working

| What you see | First thing to check |
| --- | --- |
| Web page will not open | Is the server running? Is DNS correct? Is HTTPS working? |
| Telegram bot is quiet | Did you press Start? Are bot token, bot username, and your numeric owner ID correct? |
| Instagram messages do not appear | Does Meta have the exact callback, the `messages` subscription, correct account roles and message access? |
| Messages appear but AI stays silent | Check **Pause DMs**, takeover, AI settings, activation time, and account permissions |
| An attachment has no AI answer | Handle it yourself in Instagram; this edition automates text enquiries |
| Post is waiting | Check its scheduled time, Telegram approval, approval expiry, and **Pause posting** |
| Post/reply says uncertain | Check Instagram first. Do not resend blindly |
| Meta token expired | Get a replacement through Meta, save it privately, verify the account again, and test before resuming |

To see the last app messages, use the server terminal:

```bash
docker compose logs --tail 60 app
```

Share only the relevant error message, with private keys, tokens, customer messages, and passwords removed. The [advanced guide](ADVANCED-SETUP.md) has the complete settings and developer checks.
