# What Jarvis needs from you

Restart Jarvis after any change below.

## 1. About you (2 minutes)
Open `data\about_me.md`, fill in what you like, and save. It stays on this laptop
(it is never committed to git), but Jarvis sends it to the AI model with your questions.
Do not put passwords in it. You can also just say "remember that ...".

## 2. WhatsApp (2 minutes)
Open https://web.whatsapp.com in Edge once and scan the QR code with your phone.
Test with your own number first.

## 3. Gmail and Calendar (10 minutes, free)
1. Go to https://console.cloud.google.com and create a project. Do not add billing.
2. In "APIs & Services", enable **Gmail API** and **Google Calendar API**.
3. Open "Google Auth Platform": choose **External**, enter your email, then press **Publish app**.
   (If it stays in "Testing", the sign-in expires every 7 days.)
4. "Clients" → "Create client" → **Desktop app** → download the JSON file.
5. Save it as `data\google_client.json` in the Jarvis folder.
6. In a terminal in the Jarvis folder run `uv run python -m tools._google` and approve in the
   browser. Google warns that the app is unverified: it is your own app, choose "Advanced" and continue.

## 4. Phone control with Telegram (5 minutes, free)
1. In Telegram, message **@BotFather**, send `/newbot`, and copy the token.
2. Put it in `.env` as `TELEGRAM_BOT_TOKEN=...` and restart Jarvis.
3. Send your new bot any message. It replies with your chat id.
4. Put that in `.env` as `TELEGRAM_CHAT_ID=...` and restart.

Jarvis obeys only that chat id. The laptop must be on with Jarvis running.
Messages sent while it was off are ignored.

## 5. "Do my task" (2 minutes, free)

Say what result you want, for example "find React jobs in Hyderabad on LinkedIn and tell me the top five".
Jarvis does the steps and says "completed" only after checking. It can work in three places:

| Where | Say | Setup |
|---|---|---|
| Your own browser, already logged in | "in my browser" | Add the extension (below) |
| Jarvis's own Edge window | "in your browser" | Log in once to each site, in that window |
| Any app on the screen | "on the screen" | Nothing |

If you do not say where, it uses your browser when the extension is connected, else its own.

**Add the extension once** (Edge or Chrome):
1. Start Jarvis once.
2. Open `edge://extensions` (or `chrome://extensions`) and turn on **Developer mode**.
3. Click **Load unpacked** and choose the `extension` folder inside the Jarvis folder.
4. Within half a minute it connects by itself.

Jarvis always asks before it sends, posts, pays, buys, deletes, applies or connects, even with
confirmations off. It never types passwords or OTPs and stays away from banking pages.
The pages it works on are read by Gemini's free tier, so do not use it for private matters.
LinkedIn and similar sites forbid automation: use single tasks only, never bulk messages.

## Settings in `.env`
| Setting | Meaning |
|---|---|
| `JARVIS_VOICE=Charon` | Live voice. Others: Puck, Orus, Fenrir, Kore, Aoede |
| `JARVIS_VOICE_MODE=classic` | Turn live voice off and use the old pipeline |
| `JARVIS_CONFIRM=on` | Ask "yes" before every risky action |
