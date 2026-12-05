# Guardian

Self-hosted parental control for kids on macOS with Chrome. Rules per group of apps and sites, time limits, and an AI decision for content such as YouTube videos. Parents use a web app (installable on the phone) with live activity, a timeline of on-screen time, and push notifications for access requests and tamper alerts.

**[guardian.opendle.com](https://guardian.opendle.com)** · [Self-hosting guide](docs/guide/README.md)

<p>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/live-desktop-dark.webp"><img src="site/assets/showcase/live-desktop-light.webp" alt="Live: what each kid has on screen now" width="76%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/requests-phone-dark.webp"><img src="site/assets/showcase/requests-phone-light.webp" alt="Access requests on a phone" width="22%"></picture>
</p>
<p>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/timeline-desktop-dark.webp"><img src="site/assets/showcase/timeline-desktop-light.webp" alt="Timeline of one day" width="49%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/schedule-desktop-dark.webp"><img src="site/assets/showcase/schedule-desktop-light.webp" alt="Weekly schedule and limits of a group" width="49%"></picture>
</p>
<p>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/explain-desktop-dark.webp"><img src="site/assets/showcase/explain-desktop-light.webp" alt="The reason of an AI decision" width="100%"></picture>
</p>
<p>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/challenge-dark.webp"><img src="site/assets/showcase/challenge-light.webp" alt="Challenge screen on the kid Mac" width="49%"></picture>
<picture><source media="(prefers-color-scheme: dark)" srcset="site/assets/showcase/block-dark.webp"><img src="site/assets/showcase/block-light.webp" alt="Blocked page on the kid Mac" width="49%"></picture>
</p>

<!-- Images: site/assets/showcase, made by `make -C site screenshots`. -->

## Parts

| Part | Where | What |
|---|---|---|
| Server + parent web app | `server/`, `web/`, `deploy/` | One Docker image behind your HTTPS reverse proxy. SQLite, passkeys, Web Push, OpenAI-compatible LLM. |
| Mac app | `macos/` | Menu-bar agent on the kid Mac. Checks each app and page, shows block and challenge screens, records on-screen time. Signed and notarized, published on GitHub Releases. Installs and updates (Sparkle) through your server. |
| Chrome extension | `extension/` | Published on the [Chrome Web Store](https://chromewebstore.google.com/detail/guardian/pdpmlknfdjomcnfcjofgmcblfipjiado) (unlisted) and installed by the Chrome profile. Reads the page (URL, title, YouTube channel) and shows the page block and challenge. |

## How a decision works

1. The kid opens an app or a page. The Mac app asks the server.
2. The server applies the rules of all matching groups. The most restrictive action wins: **Block** > **Challenge** > **Allow**. **AI decides** asks the LLM with the kid's age, your instructions and today's history.
3. **Block**: the kid can ask a parent. You approve or deny from the push notification or the web app.
4. **Challenge**: the kid can continue. You get a notification.

## Docs

- [Self-hosting guide](docs/guide/README.md), also at https://guardian.opendle.com/docs/: server, parents, Mac app, kid Mac, maintenance, install with an AI agent.
- [Specification](docs/spec.md) and [architecture](docs/architecture.md).
- Protocols: [device](docs/device-protocol.md), [extension](docs/extension-protocol.md). [Data model](docs/data-model.md).
- Contributors and agents: [AGENTS.md](AGENTS.md).

## License

[Apache License 2.0](LICENSE).
