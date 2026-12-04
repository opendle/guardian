# Set up a kid Mac

Do these steps once for each kid Mac. The kid account can be an admin account. Guardian cannot stop the removal of the app, but it sends you an alert.

## 1. Add the kid and the device

1. In the web app, go to **Settings** > **Kids** > **Add**. Enter the name and the birthdate. The AI gets only the age.
2. Open the kid, then **Devices** > **Add device**. Enter a device name, then select **Get pairing code**. The code is valid for 15 minutes.

## 2. Install the app

On the kid Mac, sign in to the kid account. Open `/install` on your Guardian server, for example `https://guardian.example.org/install`. Choose one of these options.

### Option 1. Install with Finder

1. Select **Download version** on the install page to get the signed Guardian app.
2. In Finder, open **Downloads**. If the file is a ZIP archive, double-click it to extract **Guardian**.
3. Drag **Guardian** to **Applications**.
4. Open **Guardian** from **Applications**.

### Option 2. Install with Terminal

Copy the command from the install page. Paste it in Terminal and press Return. The command downloads the signed app, moves it to **Applications** and opens it.

### Approve and pair the app

1. If macOS asks, approve **Guardian** in **System Settings** > **General** > **Login Items & Extensions**. The app then starts at each login and starts again if it stops.
2. In the **Pair This Mac** window, enter the server address and the pairing code. Select **Pair**.
3. Optional: in the menu bar icon, select **Allow Window Titles…**. Then allow Guardian in **System Settings** > **Privacy & Security** > **Accessibility**. The timeline then shows the window titles of apps.

## 3. Install the Chrome profile

The Chrome profile installs the Guardian extension in each Chrome profile. The kid cannot turn it off or remove it. The profile also turns off Incognito, Guest mode and new Chrome profiles.

1. On the install page, select **Chrome profile**.
2. Open the downloaded file.
3. Open **System Settings** > **General** > **Device Management**. Open **Guardian: Chrome**, then select **Install**.
4. Restart Chrome. After some seconds, `chrome://extensions` shows the extension with "Installed by your administrator". The setup window of the app then shows **Done**.

If the extension does not show, open `chrome://policy` and look for `ExtensionInstallForcelist`.

### Without the Chrome profile

Use this only if you cannot install the profile. Chrome must allow developer mode.

1. In the setup window of the app, step **Add the Chrome Extension**, select **Open**.
2. Turn on **Developer mode** (top right). Keep it on: the extension updates need it.
3. In the setup window, select **Show Folder**. The app copies the folder path.
4. In Chrome, select **Load unpacked**. Press Command-Shift-G, paste the path and select the folder.
5. Do these steps again for each Chrome profile.

## 4. Check

In the web app, open **Live**. The kid Mac shows **Online**, with the app or the page on screen.

## Use the kid Mac yourself

To use a kid Mac without limits for some time:

1. In the web app, open the kid > **Devices** > **Unlock code**. Select the duration (15 minutes to 2 hours). The code is valid for 10 minutes, one time.
2. On the Mac, select the menu bar icon > **Unlock This Mac…**. Enter the code and select **Unlock**.

While the Mac is unlocked, it shows no block and records no activity. To stop before the end, select the menu bar icon > **Lock Now**.

Next: [run and maintain](operations.md).
