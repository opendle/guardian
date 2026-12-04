# site/

Owner: site agent. Public website at https://guardian.opendle.com: home page, self-hosting guide, privacy policy. Static Hugo site, served by nginx (unprivileged, port 8080). No JavaScript, no trackers, no third-party requests: the CSP in `nginx.conf` blocks them.

## Layout

| Path | What |
|---|---|
| `layouts/index.html` | Home page. Marketing text lives here. |
| `content/_content.gotmpl` | Makes the guide pages from `../docs/guide/*.md` (order: `params.guide` in `hugo.toml`) and `/privacy/` from `../docs/privacy.md`. |
| `layouts/docs/` | Guide pages (HTML and Markdown). `/docs/` renders `../docs/guide/README.md`. |
| `layouts/partials/doc-link.html` | Link rewrite: a published doc goes to its site URL, another repo path goes to GitHub. |
| `layouts/index.llms.txt` | `/llms.txt`, the index for agents. |
| `assets/css/site.css` | All styles. Tokens follow `web/src/styles/tokens.css`. |
| `assets/showcase/`, `data/showcase.json` | Screenshots (WebP, light and dark) and their sizes. Made by `scripts/showcase.sh`. |
| `static/` | Fonts (OFL, from `web/`), icons, `og-image.png`, `robots.txt`. |
| `Dockerfile`, `Dockerfile.dockerignore` | Build context is the repo root: the image needs `docs/guide/` and `docs/privacy.md`. |

## The guide

- The source is `docs/guide/` (shared). It reads well on GitHub and on the site. Edit it there, never in `site/`.
- Each file starts with `# Title` and one lead paragraph (the page description). Link other pages with relative paths (`server.md`, `../privacy.md`). Use `> [!WARNING]` for a callout.
- New guide page: add the file, then add its name to `params.guide` in `hugo.toml` (order = sidebar order). `make test` fails when a file is not listed.
- Each page is also Markdown at `/docs/<name>.md`, with absolute links. Agents start at `/llms.txt`.

## Commands (keep `Makefile` in sync)

| Target | Does |
|---|---|
| `make setup` | install Hugo (Homebrew) |
| `make dev` | live preview on http://127.0.0.1:1313 |
| `make build` | static site into `public/` |
| `make lint` | Hugo build with warnings as errors, `shellcheck` |
| `make test` | `scripts/check.sh`: build the image, start it, check routes, links, headers, agent Markdown |
| `make screenshots` | `scripts/showcase.sh`: run `make -C ../web screenshots` and `make -C ../extension screenshots`, convert the selected scenes to WebP, write `data/showcase.json` and `static/og-image.png`. `NO_CAPTURE=1` converts the existing PNGs only. |
| `make deploy` | `scripts/deploy.sh` (see Deploy) |

## Screenshots

The root `README.md` shows the same files: keep the scene names. Refresh them when a shown screen changes: `make screenshots`, then look at the home page with `make dev`. To show another screen, edit the `scenes` list in `scripts/showcase.sh` and the matching `shot.html` call in `layouts/index.html`. Demo data comes from the server (`pc-admin demo-seed`).

## Rules

- Describe only functions that the product has. Read `docs/spec.md` and the guide before you change marketing text.
- Follow root AGENTS.md > UI/UX rules. Check light, dark, phone (390 px) and desktop after each layout change.
- Pin base images to exact versions that are at least 14 days old.

## Deploy

| Host | URL | Image |
|---|---|---|
| `docker03.opendle.com` | https://guardian.opendle.com | `registry.opendle.com/guardian-public` |

DNS, Cloudflare and the Pangolin resource exist. The `guardian-public` role in `../ansible` sets the container and its Traefik labels. Change the deployment only through that role.

`make deploy`, after the commit is pushed:

1. Refuses uncommitted changes in `site/` or the published docs, and a `HEAD` that is not on `origin/main`.
2. Builds `linux/amd64`, pushes `registry.opendle.com/guardian-public:<commit>` and `:latest`.
3. Runs `ansible-playbook pb/enforce.yml --limit docker03.opendle.com --tags guardian-public` in `../ansible` with the commit as `guardian_public_image_tag`.
4. Waits until `https://guardian.opendle.com/healthz` reports the commit.

Needs: a Docker login for `registry.opendle.com`, and 1Password unlocked (Ansible vault). Deploy after each change of `site/`, `docs/guide/` or `docs/privacy.md`. No owner approval is necessary.
