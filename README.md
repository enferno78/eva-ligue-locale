# EVA Ligue Locale

Unofficial Windows tool that prepares the Liquipedia EVA pages for EVA local leagues: the monthly league page and the split ranking page, built from the public part of competitive.eva.gg.

It is not affiliated with EVA France or Liquipedia. It never publishes anything: you check and publish on Liquipedia yourself.

## Installation (Windows)

1. Install **Python 3.12** from [python.org](https://www.python.org/downloads/) and tick "Add python.exe to PATH". Avoid the Microsoft Store version.
2. Download the latest version from the **Releases** section of this repository, then unzip it.
3. Double-click "Installer EVA Ligue Locale.pyw" and choose your shortcuts.

The program is installed in `%LOCALAPPDATA%\Programs\EVA Ligue Locale`, without administrator rights. To update, close the program and run the installer again: your settings are kept.

Without the installer, double-clicking "eva_ligue_locale.py" is enough (a console window may appear). The installer creates "EVA Ligue Locale.pyw" from "eva_ligue_locale.py": the repository keeps a single code file.

## Verify the program

Before using a downloaded file, compare its SHA-256 hash with the one published in the Release:

    Get-FileHash '.\EVA Ligue Locale 2.7.zip'

If they differ, do not use the file.

## Usage

- **First launch**: a 3-step assistant opens (optional Chrome script, hall referees, page folder).
- **Month screen**: choose the month, then click "Prepare the month". Each city is colour-coded: green (up to date), orange (to publish), red (missing information on the EVA side), grey (not prepared yet).
- **Right-click a city**: copy or open the page, see differences with Liquipedia, create team templates, copy the message to the referee.
- **"One league" tab**: for a single case (tournament ID or link).
- **Automatic preparation**: the program can prepare a month by itself once its leagues are finished.

The full user guide is in `LISEZMOI.txt` (French).

## Chrome script (optional)

With the Tampermonkey extension, the `EVA Ligue Locale.user.js` script pastes the code on Liquipedia and fills in team template forms. It only acts on local league pages opened by the program, and never clicks "Save", "Publish" or "Create templates".

## Respect for the websites

- The program sends slow, spaced-out requests to competitive.eva.gg, one at a time, and pauses if the site is overloaded.
- For Liquipedia, it only uses the read-only API and never edits anything.
- It never asks for a password.

## Build an executable (optional)

With PyInstaller, from the program folder:

    pip install pyinstaller
    pyinstaller --onefile --windowed --icon "EVA Ligue Locale.ico" --version-file version_info.txt "eva_ligue_locale.py"

## Tests

The `tests/` folder contains automated tests. Example:

    python tests\test_security4.py "path\to\the\folder"

Tested with Python 3.12 (also compatible with 3.8+).

## Security

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## License

GPL-3.0. See the [LICENSE](LICENSE) file.
