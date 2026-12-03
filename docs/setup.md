# Setup guide

For the parent. Each step is one action. Replace `pc.example.org` with your host name.

## 1. Deploy the server

You need: a Linux host with Docker and Docker Compose, an HTTPS reverse proxy, a DNS name.

1. Get the code on the host:
   ```sh
   git clone <repo-url> parental-control && cd parental-control
   ```
2. Create the settings file:
   ```sh
   cp deploy/.env.example deploy/.env
   ```
3. Edit `deploy/.env`:

   | Variable | Value |
   |---|---|
   | `PUBLIC_URL` | The HTTPS address of the server, for example `https://pc.example.org`. No trailing slash. |
   | `LLM_BASE_URL` | An OpenAI-compatible endpoint, for example `https://api.openai.com/v1`. |
   | `LLM_API_KEY` | The key for that endpoint. |
   | `LLM_MODEL` | The model name, for example `gpt-6-luna`. |
   | `LLM_REASONING_EFFORT` | Optional. `low` for reasoning models (faster decisions). |
   | `TZ` | Your time zone, for example `Europe/Paris`. You can change it later in Settings. |

   Passkeys and push notifications are bound to the host of `PUBLIC_URL`. If you change the host later, each adult must add a new passkey and turn on notifications again.
4. Build and start:
   ```sh
   docker compose -f deploy/docker-compose.yml up -d --build
   ```
5. Check:
   ```sh
   curl -s localhost:8787/healthz
   ```
   The answer is `{"ok":true}`.

All data is in `deploy/data/` (the container volume `/data`): the database, the push keys and the Mac app updates.

The container listens on port 8787 on all interfaces. If the proxy runs on the same host, you can change the port line in `deploy/docker-compose.yml` to `"127.0.0.1:8787:8787"`.

### Published image

Each push to `main` that changes `server/`, `web/` or `deploy/` publishes the image to GitHub (workflow `.github/workflows/image.yml`, `linux/amd64` and `linux/arm64`):

| Tag | Content |
|---|---|
| `ghcr.io/tubededentifrice/parental-control:latest` | The last build of `main`. |
| `ghcr.io/tubededentifrice/parental-control:sha-<commit>` | One build. Use it to go back to a version. |

To use it in place of a local build:
```sh
docker run -d --name parental-control --restart unless-stopped -p 8787:8787 \
  --env-file deploy/.env -v "$PWD/deploy/data:/data" \
  ghcr.io/tubededentifrice/parental-control:latest
```

To upgrade: `docker pull ghcr.io/tubededentifrice/parental-control:latest`, then remove the container and run the same command again. On Unraid: Docker > **Check for Updates**, then **apply update**. The data stays in `/data`. The server updates the database at start.

If the package is private, run `docker login ghcr.io` first.

### Reverse proxy

The proxy must:
- pass `Host` and `X-Forwarded-For`/`X-Forwarded-Proto`;
- not buffer the event streams (`/api/live`, `/api/device/v1/stream`);
- keep these streams open for at least 90 s without data;
- not ask for a login (for example Cloudflare Access): the Mac app cannot pass it. The server has its own passkey login. With a Cloudflare tunnel, the tunnel rule for this host must not require Access.

Caddy:

```
pc.example.org {
	reverse_proxy 127.0.0.1:8787
}
```

nginx (inside your `server { … }` block for `pc.example.org`, with TLS):

```nginx
location / {
    proxy_pass http://127.0.0.1:8787;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_read_timeout 120s;
}
```

### LLM

The server asks the LLM only for groups with the "AI decides" rule (for example YouTube). Without `LLM_*`, these subjects get a challenge, and Settings shows "AI not set up". Write your rules for the AI in Settings > Instructions for the AI (all kids) and in each kid profile. Example: "Science, engineering and learning videos are fine. Block attention-grabbing entertainment such as MrBeast, pranks and challenge videos."

## 2. Add the first adult

1. Make an invite link:
   ```sh
   docker compose -f deploy/docker-compose.yml exec parental-control pc-admin invite --name "Your name"
   ```
2. Open the link on your phone or computer. It is valid for 24 h, one time.
3. Select **Create passkey**.
4. On iPhone: open the site in Safari, select Share > **Add to Home Screen**, then open it from the home screen. Push notifications on iOS work only from the home screen app.
5. Go to **Settings** > **Notifications** and turn on **This device**.

To add another adult: Settings > Adults > **Invite**.

## 3. Release the Mac app

Kid Macs install the app from your server, and update from it. Do this on your Mac, in a clone of the repo, before you set up the first kid Mac.

### One time

1. Install the tools: Xcode, then `brew install xcodegen`.
2. Make the Developer ID certificate. Only the Account Holder of the Apple Developer team can do this.
   1. Open Xcode > Settings > Accounts. Select your team, then **Manage Certificates**.
   2. Select **+** > **Developer ID Application**.
   3. Check:
      ```sh
      security find-identity -v -p codesigning | grep "Developer ID Application"
      ```
3. Make the notary profile.
   1. Create an app-specific password at account.apple.com > Sign-In and Security > App-Specific Passwords.
   2. Store it (the command asks for the password):
      ```sh
      xcrun notarytool store-credentials parental-control-notary --apple-id <your Apple ID> --team-id <your team ID>
      ```
4. Make the Sparkle update key. The private key goes into your login Keychain.
   ```sh
   make -C macos sparkle-keys
   ```
5. Back up the Sparkle key to a safe place, out of the repo. If you lose it, each kid Mac needs a manual reinstall.
   ```sh
   macos/build/SourcePackages/artifacts/sparkle/Sparkle/bin/generate_keys -x ~/sparkle-private-key.txt
   ```

Without steps 2 and 3, you can release with `ALLOW_DEV_SIGNING=1` (Apple Development signature, no notarization). Then, on each kid Mac, after the first copy to Applications, run once:
```sh
xattr -dr com.apple.quarantine "/Applications/Parental Control.app"
```

### Each release

1. Increase `MARKETING_VERSION` in `macos/Config/Base.xcconfig` (for example `1.0.1`). The build number is the git commit count.
2. Build, sign, notarize and publish to the data folder of the server:
   ```sh
   RELEASE_DEST=<ssh host>:<repo path on the host>/deploy/data/updates/macos make -C macos release
   ```
   `RELEASE_DEST` can also be a local folder.
3. Check:
   ```sh
   curl -s https://pc.example.org/updates/macos/appcast.xml
   ```

The appcast and the zip go to `deploy/data/updates/macos/` on the server. The server publishes them at `https://pc.example.org/updates/macos/`. The appcast keeps the last 5 versions. Kid Macs check every hour and install a new version at once. The release also publishes the Chrome extension as a signed `.crx` to `deploy/data/updates/chrome/` (it needs the extension key in the Keychain, service `parental-control.extension-key`). Chrome updates the extension from there.

## 4. Set up a kid Mac

Do these steps once per kid Mac. The kid account can be an admin account: the app cannot stop removal, but you get an alert.

### Kid and device

1. In the web app: Settings > Kids > **Add**. Enter the name and the birthdate. The AI gets the age, not the birthdate.
2. Open the kid, then **Devices** > **Add device**. Enter a device name, then select **Get pairing code**. The code is valid for 15 minutes.

### App

1. On the kid Mac, open `https://pc.example.org/install` (or the sign-in page > **Install on a Mac**). No sign-in is necessary.
2. Copy the command, paste it in Terminal and press Return. It downloads the latest release, puts **Parental Control** in Applications and opens it. It also works before Apple notarizes the release.

   Or select **Download**, unzip, and move **Parental Control** to Applications. A release that is not notarized then needs this command once: `xattr -dr com.apple.quarantine "/Applications/Parental Control.app"`.
3. If macOS asks, approve **Parental Control** in System Settings > General > Login Items & Extensions. The app then starts by itself at each login and restarts if it stops.
4. In the **Pair This Mac** window, enter the server address (`https://pc.example.org`) and the pairing code. Select **Pair**.
5. Optional: in the menu bar icon, select **Allow Window Titles…** and allow Parental Control in System Settings > Privacy & Security > Accessibility. The timeline then shows window titles of apps.

### Chrome profile and extension

The Chrome profile installs the extension in each Chrome profile. The kid cannot turn it off or remove it, and developer mode is not necessary. The profile also turns off Incognito, Guest mode and new Chrome profiles.

1. On the kid Mac, on the install page, select **Chrome profile**.
2. Open the downloaded file.
3. Open System Settings > General > Device Management. Open **Parental Control: Chrome**, then select **Install**.
4. Restart Chrome. After some seconds, the extension shows in `chrome://extensions` with "Installed by your administrator". The app setup window then shows **Done**.
5. If the extension does not show, open `chrome://policy` and look at `ExtensionInstallForcelist`. Chrome refuses an extension from outside the Chrome Web Store on a Mac that is not enrolled in MDM ("[BLOCKED] … not detected as enterprise managed"). Then use the unlisted Chrome Web Store item ([listing guide](chrome-web-store.md)).

If you installed the profile before the server had a `.crx` (`updates/chrome/` is empty before the first Mac release with the extension key), install the profile again.

Unpacked install (only without the profile, and only where developer mode is available):

1. In the setup window, step **Add the Chrome Extension**, select **Open** (or open `chrome://extensions` in Chrome).
2. Turn on **Developer mode** (top right). Keep it on: the extension updates need it.
3. In the setup window, select **Show Folder**. The app copies the folder path.
4. In Chrome, select **Load unpacked**. Press Command-Shift-G, paste the path, and select the folder.
5. Repeat for each Chrome profile.

## Unlock a kid Mac

To use a kid Mac yourself without limits:

1. In the web app, open the kid > Devices > **Unlock code**. Select how long (15 min to 2 h). The code is valid 10 minutes, one time.
2. On the Mac, select the menu bar icon > **Unlock This Mac…**, enter the code, and select **Unlock**.

While unlocked, the Mac shows no block and records no activity. The device shows "Unlocked until …" in the web app. To end it early, select the menu bar icon > **Lock Now**.

## 5. Backups

The server data is in `deploy/data/`. Back up the database without a stop:

```sh
docker compose -f deploy/docker-compose.yml exec parental-control python -c "import sqlite3; sqlite3.connect('/data/app.db').backup(sqlite3.connect('/data/backup.db'))"
```

Then copy these files to your backup:
- `deploy/data/backup.db` (rules, kids, history);
- `deploy/data/vapid_private.pem` and `deploy/data/vapid_public.txt` (without them, push notifications stop until each adult turns them on again);
- `deploy/data/updates/` (Mac app releases);
- `deploy/.env`.

On your Mac, keep the Sparkle key backup (section 3).

To restore:
1. Stop the server:
   ```sh
   docker compose -f deploy/docker-compose.yml down
   ```
2. Delete `deploy/data/app.db-wal` and `deploy/data/app.db-shm` if they exist.
3. Copy `backup.db` to `deploy/data/app.db`. Copy back the other files.
4. Start the server:
   ```sh
   docker compose -f deploy/docker-compose.yml up -d
   ```

## 6. When protection is off

The web app shows each device status on the kid page (Devices) and on the Live page. Bad states also show a red dot next to the kid.

| Status | Meaning | Push |
|---|---|---|
| Online | The app runs and sends data. | |
| Locked | The Mac screen is locked. | |
| Asleep | The Mac sleeps. | |
| Off | The Mac was shut down or the kid logged out. | |
| App stopped | The app was quit. | "The app was quit. Protection is off." |
| Silent | No contact for 5 minutes (no network, or the app was killed). Also after 24 h asleep without contact (no push). | "No contact. Protection may be off." |
| Extension missing | Chrome is open without the extension (removed, turned off, or a profile without it). | "The Chrome extension is missing or off." |
| Unpaired | The kid unpaired the Mac from the menu. | "The device was unpaired." |
| Waiting to pair | The device has a pairing code but is not paired yet. | |
| Removed | You removed the device. | |

The timeline also shows "App was force-quit" when the app restarts after a kill or a crash. You get the push "The app was stopped without a clean exit."

On the kid Mac:
- If the extension is missing, a full-screen message covers Chrome, with one button to open the extension page.
- If the app does not run, the extension blocks each web page with "Parental Control is not running".
- Without network, the app uses its last decisions. New subjects get a challenge.

To stop the alert pushes, turn off Settings > Notifications > **Device alerts**.
