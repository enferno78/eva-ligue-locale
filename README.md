# EVA Ligue Locale

EVA Ligue Locale is a Windows desktop program that prepares Liquipedia pages for EVA local leagues. It reads publicly available tournament and league information, prepares the monthly league page and the split ranking page, and compares the prepared result with what is already on Liquipedia. It is a preparation and review tool: **it never publishes or saves changes to Liquipedia. You review the result and publish manually.**

The project is approved by EVA France for reading the public EVA site, provided the request limits below are respected.

## Features

- Prepare monthly local-league pages and split ranking pages, city by city.
- Compare the prepared pages with Liquipedia and show what is up to date, needs publishing, or has incomplete information.
- Flag missing tournament information (for example, missing match scores or maps) and draft a message to the city's referent. The referent's Discord name can be configured; you decide whether and where to send the copied draft.
- Prepare team templates and help identify missing templates.
- Optionally use the Chrome userscript to paste prepared page code into the Liquipedia edit form and fill team-template forms. It may open the preview, but it **never clicks Publish/Save or Create templates**. You inspect the page and take those actions yourself.

## Requirements

- Windows (the application and installer are designed for Windows).
- Python 3.8 or later, with Tkinter. On Windows, Tkinter is normally included with the Python installer. Download Python from [python.org](https://www.python.org/downloads/) and enable **Add python.exe to PATH** during setup if you plan to run the installer directly.
- No third-party Python packages are required by the application.

## Installation

1. Download and extract the project ZIP so that its files remain together.
2. Install Python 3.8+ from python.org if it is not already installed.
3. Double-click **Installer EVA Ligue Locale.pyw**, choose any shortcuts you want, and select **Install**. The installer installs for the current Windows user under `%LOCALAPPDATA%\Programs\EVA Ligue Locale`; administrator privileges are not required. It can also create desktop, Start menu, or Windows startup shortcuts.
4. Alternatively, run **EVA Ligue Locale.pyw** directly without installing.

To update, close the application, extract the new release, and run the installer again; your settings are retained. To uninstall, use **Windows Settings > Installed apps** or run the installer and choose **Uninstall**. The uninstaller asks whether to remove settings as well.

For the full step-by-step guide (in French), see [`LISEZMOI.txt`](LISEZMOI.txt).

## Getting started and use

1. Start the application. The initial setup assistant can configure the optional Chrome userscript, city referents, automatic preparation, and the folder for exported pages. It can be reopened from **Help > Startup assistant**.
2. In the **Month** view, select a month and choose **Prepare month**. The program processes cities and prepares each monthly page and split ranking page, then checks Liquipedia without changing it.
3. Review each city's status:
   - **Green:** the prepared material is up to date on Liquipedia.
   - **Orange:** a page or ranking page needs to be created or updated; review and publish it yourself.
   - **Red:** information is missing from the EVA site or an error needs attention. Use the city's context menu to copy the drafted message for its referent; after the information is corrected, reload that city.
   - **Gray:** not prepared yet.
4. Use a city's context menu to copy or open its page, compare differences, create team templates, copy the referent message, or reload data. Double-clicking a city copies its page code and opens the Liquipedia edit page.
5. On Liquipedia, inspect the edit form and preview carefully. Paste with **Ctrl+V**, or use the optional userscript. Create any missing team templates yourself first, then make any desired page changes and publish manually.

The **One tournament** tab can prepare content for an individual tournament when you paste its ID or link. Prepared pages can also be copied or saved locally as text files. Settings, including referents and name mappings, are stored under `%APPDATA%\EVA Ligue Locale` and persist across updates.

### Optional Chrome userscript

The bundled **EVA Ligue Locale.user.js** works with the Tampermonkey extension. Install it from the application's **Tools > Chrome userscript** instructions. It acts only on Liquipedia EVA pages opened by this program with its `evall=1` marker (and on the supported personal test page). On an edit page it can paste the prepared code and open the preview; on a team-template page it fills the form. It does not save pages or create templates. Automatic clipboard reading requires granting Liquipedia clipboard permission in Chrome; if you do not grant it, you can paste manually with **Ctrl+V**. Review the permission implications before allowing clipboard access.

## Responsible use and safety

EVA France has authorized use of the public EVA site subject to these limits:

- Only one request at a time.
- At least 0.5 seconds between requests (no more than two requests per second).
- The program waits longer when the site is slow, honors a server request to slow down, and pauses after repeated server errors.

The program also throttles Liquipedia reads according to its API limits; it does not make automated edits. Network connections use HTTPS with certificate verification. The program does not ask for passwords. Review the in-app messages and the French guide before use.

## Project files

- `EVA Ligue Locale.pyw` — graphical application.
- `Installer EVA Ligue Locale.pyw` — Windows per-user installer and uninstaller.
- `EVA Ligue Locale.user.js` — optional Tampermonkey userscript.
- `LISEZMOI.txt` — detailed usage and safety guide in French.
- `LICENSE` — GNU General Public License, version 3.

## License

Copyright (C) 2026 enferno. This project is licensed under the GNU General Public License v3.0 (GPL-3.0). See [`LICENSE`](LICENSE) for the complete license text.
