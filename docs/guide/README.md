# Self-host Guardian

Guardian runs on your own server. You keep all the data. Do these steps in this order.

| Step | Where | Time |
|---|---|---|
| 1. [Deploy the server](server.md) | A Linux host with Docker | 15 min |
| 2. [Add the parents](parents.md) | Your phone | 5 min |
| 3. [Publish the Mac app](mac-app.md) | Your Mac, with Xcode | 30 min |
| 4. [Set up a kid Mac](kid-mac.md) | Each kid Mac | 10 min |
| 5. [Run and maintain](operations.md) | The server | When necessary |

An AI coding agent can do most of these steps for you. See [Install with an AI agent](agents.md).

## What you need

- A Linux host with Docker Engine and Docker Compose (`linux/amd64` or `linux/arm64`). A NAS or a small VPS is sufficient.
- A DNS name for the server, for example `guardian.example.org`, and an HTTPS reverse proxy for it.
- A Mac with Xcode to build the Mac app. An Apple Developer Program membership is recommended, but not necessary.
- One Mac with Chrome for each kid.
- Optional: an OpenAI-compatible LLM endpoint and key, for the **AI decides** rule.

## How the parts connect

```
Parent phone ──HTTPS──▶ Your server (Docker) ◀──HTTPS── Kid Mac
  web app                rules, history,                Guardian app
  push                   Mac app updates                 └─ Chrome extension
                           └──▶ LLM endpoint (optional)
```

- The server makes all decisions and keeps all history. The kid Mac has no rules.
- The Mac app installs and updates from your server.
- The Chrome extension comes from the Chrome Web Store. It talks only to the Mac app on the same Mac.
- No data goes to the developers of Guardian. See the [privacy policy](../privacy.md).
