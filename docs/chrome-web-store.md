# Chrome Web Store listing

The extension is on the [Chrome Web Store](https://chromewebstore.google.com/detail/guardian/pdpmlknfdjomcnfcjofgmcblfipjiado) as an **unlisted** item (`pdpmlknfdjomcnfcjofgmcblfipjiado`). Reason: Chrome on a Mac that is not enrolled in MDM installs by policy only extensions from the Chrome Web Store (`chrome://policy` shows "[BLOCKED] … not detected as enterprise managed" for an extension from another server).

## One time (parent)

1. Open https://chrome.google.com/webstore/devconsole with your own Google account (not the account of a kid). Pay the registration fee (5 USD, one time).
2. Select **New item**. Upload `extension/out/guardian-store-<version>.zip` (`make -C extension store STORE_VERSION=<version>`).
3. Fill the tabs with the values below. Then select **Submit for review**.
4. Send the agent the item ID and the public key (Package tab > **View public key**). The agent sets them in `extension/public/manifest.json` (`key`), the Mac app and the server policy.

## Automatic updates (one-time setup)

Each Mac release (`make -C macos release`) uploads the bundled extension (`guardian-store-<version>.zip`) and submits it for review. It needs:

1. Google Cloud console (https://console.cloud.google.com): create a project, then enable the **Chrome Web Store API** (APIs & Services > Library).
2. IAM & Admin > Service accounts > **Create service account** (no roles). Open it > Keys > Add key > **JSON**. Keep the downloaded file.
3. Developer Dashboard > **Account**: add the service account email. Copy the publisher ID (Publisher > Settings) and the item ID (Package tab).
4. On the parent Mac, store the key in the login Keychain, then delete the file:
   ```sh
   security add-generic-password -U -s guardian.cws-service-account -a cws -w "$(base64 -i <key file>.json)"
   ```
5. Put the publisher ID and the item ID in `extension/store.json`. Check: `CWS_SERVICE_ACCOUNT_JSON="$(security find-generic-password -s guardian.cws-service-account -w | base64 -d)" node extension/scripts/cws-publish.mjs --status`.

If a version still waits for review, the release skips the upload (the next release sends a newer one). `CWS_REPLACE_PENDING=1` cancels the waiting review and submits the new version. Manual upload: `node extension/scripts/cws-publish.mjs <zip>` with the same variable.

## Listing values

| Field | Value |
|---|---|
| Name | Opendle Guardian Open Source |
| Summary | Applies family screen-time rules in Chrome with block pages and reminders, connected to the local Guardian Mac app. |
| Category | Productivity > Tools (or Family) |
| Language | English |
| Visibility | **Unlisted** |
| Icon | `extension/out/store/icon-128.png` |
| Promo tile | `extension/out/store/promo-440x280.png` |
| Screenshots | `extension/out/store/*.png` (1280×800, from `make -C extension screenshots store`) |
| Privacy policy | https://guardian.opendle.com/privacy/ |
| Homepage | https://guardian.opendle.com |

Description:

> Opendle Guardian Open Source applies self-hosted family screen-time rules to web pages in Chrome. When a page hits a family rule, it shows a block page with an "Ask a parent" option or a short reminder before the page opens.
>
> This extension connects only to the open-source Guardian Mac app on the same computer (127.0.0.1) when installed by Chrome policy on a family Mac. Installed on its own without Chrome policy, it stays idle and does not change or block web pages. All data goes to the family's own server. Nothing goes to the developer or to third parties.

Single purpose:

> Apply the family screen-time rules of the local Guardian Mac app to web pages in Chrome.

Permission justifications:

| Permission | Justification |
|---|---|
| `tabs` | Know which tab is on screen and its address, to check it against the family rules and to show a block page. |
| `storage` | Keep the state of open "Ask a parent" requests across service worker restarts. |
| `alarms` | Reconnect to the Mac app and keep the connection alive. |
| `scripting` | Add the reminder and block layer to tabs that were open before the extension started. |
| Host permission `<all_urls>` | The family rules can apply to any web site. The content script reads the page title and metadata and shows the reminder layer. |
| Remote code | No. All code is in the package. |

Data usage: select "Web history" and "Website content". Confirm: not sold, not used for unrelated purposes, not used for credit. The data goes only to the Mac app on the same computer (`127.0.0.1`), which sends it to the server of the family.
