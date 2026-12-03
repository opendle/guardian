# Chrome Web Store listing

The extension is on the Chrome Web Store as an **unlisted** item. Reason: Chrome on a Mac that is not enrolled in MDM installs by policy only extensions from the Chrome Web Store (`chrome://policy` shows "[BLOCKED] … not detected as enterprise managed" for an extension from another server).

## One time (parent)

1. Open https://chrome.google.com/webstore/devconsole with your own Google account (not the account of a kid). Pay the registration fee (5 USD, one time).
2. Select **New item**. Upload `extension/out/parental-control-store-<version>.zip` (`make -C extension store STORE_VERSION=<version>`).
3. Fill the tabs with the values below. Then select **Submit for review**.
4. Send the agent the item ID and the public key (Package tab > **View public key**). The agent sets them in `extension/public/manifest.json` (`key`), the Mac app and the server policy.

## Each update

Upload a new zip with a higher version (`make -C extension store STORE_VERSION=<Mac release version>`, for example `1.0.0.62`), then **Submit for review**. Chrome updates the extension after the review.

## Listing values

| Field | Value |
|---|---|
| Name | Parental Control |
| Summary | Companion of the Parental Control Mac app for self-hosted family screen time rules. |
| Category | Productivity > Tools (or Family) |
| Language | English |
| Visibility | **Unlisted** |
| Icon | `extension/public/icons/icon-128.png` |
| Screenshots | `extension/out/store/*.png` (1280×800, from `make -C extension screenshots store`) |
| Privacy policy | https://github.com/tubededentifrice/parental-control/blob/main/docs/privacy.md |
| Homepage | https://github.com/tubededentifrice/parental-control |

Description:

> Parental Control is a self-hosted parental control for Mac and Chrome. This extension works only with the Parental Control Mac app on the same computer. It reports the page on screen to the app, and shows the decision of the family rules: a block page with "Ask a parent", or a short reminder before the page opens. All data goes to the server of the family. Nothing goes to the developer or to third parties.

Single purpose:

> Apply the family screen time rules of the Parental Control Mac app to web pages in Chrome.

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
