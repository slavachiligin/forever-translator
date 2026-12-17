<p align="center">
  <img src="https://translator.chilldevs.com/img/og.png" alt="Forever Translator" width="720">
</p>

<h1 align="center">Forever Translator</h1>

<p align="center">
  <b>Real-time chat translator overlay for World of Warcraft (WoW Forever).</b><br>
  Understand any chat. Reply in any language. Without touching the game.
</p>

<p align="center">
  <a href="https://translator.chilldevs.com/"><b>Website &amp; download</b></a> ·
  <a href="docs/PRIVACY.md">Privacy policy</a> ·
  <a href="#code-signing">Code signing</a> ·
  <a href="LICENSE">MIT license</a>
</p>

<p align="center">
  <a href="https://github.com/slavachiligin/forever-translator/actions/workflows/build.yml"><img src="https://github.com/slavachiligin/forever-translator/actions/workflows/build.yml/badge.svg" alt="Build"></a>
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-5b5bd6" alt="Windows 10 | 11">
  <img src="https://img.shields.io/badge/license-MIT-43d17a" alt="MIT">
</p>

---

Forever Translator reads the game chat **from the screen**, translates foreign-language messages and shows
the translation in a small overlay right above the chat, colored like the original channel. Game slang and
abbreviations (`LF1M UBRS`, `HR`, `T0.5`, `fd`, `sum pls`…) are explained in brackets, so even veteran
shorthand makes sense. When you want to answer, type in your own language: the reply is translated into the
language of the person you are talking to and placed on the clipboard together with the right channel
command (`/p`, `/ra`, `/w Name`) — you paste it and press Enter yourself.

> **Early version.** For now it is made for Russian-speaking players: chat is translated **into Russian only**,
> and the interface is in Russian. Messages in 20+ languages are understood. Expect occasional bugs — please
> [report them](https://github.com/slavachiligin/forever-translator/issues).

## Features

- **Live chat mirror.** Translations appear above the chat in the same order and colors as the game chat;
  hover the chat to see translations of older lines. Messages already in your language are skipped. Names keep
  their in-game class color; the original language tag is optional.
- **Game-aware translation.** A built-in dictionary of 200+ WoW terms (raids, dungeons, roles, class
  abilities, loot rules, raid marks) keeps translators from turning *pull* into "drag" or *taunt* into
  "mockery". Explanations in brackets are optional — or keep abbreviations exactly as written.
- **Reply translation.** Write in Russian, get the reply in the language of your group or whisper partner,
  ready to paste into the right channel.
- **Keyboard layout indicator (optional, off by default).** A small «РУС»/«ENG» box over the game shows
  the current keyboard layout, so you see it before typing in chat. It only reads the layout from Windows
  and never switches it.
- **Several translators.** Yandex Translate and Google Translate out of the box, plus MyMemory and DeepL.
  Optionally **Google Gemini** with your own free API key — it receives a few previous lines as context and
  translates chat the way a player would. If one service is slow or down, the next one takes over.
- **Offline OCR.** Text is recognized locally with PP-OCR models (PaddleOCR, Apache-2.0) on ONNX Runtime;
  screenshots never leave your computer. Recognition lowers its rate on slower machines so the game keeps
  running smoothly.
- **Robust to OCR noise.** Mixed Cyrillic/Latin look-alikes, cut-off channel labels, small caps and stray
  accents are repaired before translation; addon messages (loot rolls, boss timers) are recognized as such.
- **Tray app with a proper installer.** Installs into Program Files, adds Start-menu and desktop shortcuts,
  and uninstalls cleanly from *Settings → Apps*. Updates are small, delta-based and signed.

## Fair play

Forever Translator works like a screenshot tool and never interacts with the game client:

- it does **not** read or write game memory and does not inject code;
- it does **not** press keys, send input or automate anything — you paste and send replies yourself;
- it does **not** modify game files, addons or settings.

The overlay is a regular topmost window; it can be hidden from screenshots and streams.

## Install

1. Download `ForeverTranslatorSetup.exe` from **https://translator.chilldevs.com/**.
2. Run it, choose the folder (default: `C:\Program Files\Forever Translator`) and click *Install*.
3. Run WoW in *Windowed (Fullscreen)* mode. On first start, drag the blue frame over your chat window and the
   dark frame to where translations should appear, then click *Done*.

Default hotkeys (changeable in the tray menu; they only work while WoW is in front):

| Action | Keys |
|---|---|
| Translate a reply | `Shift+Enter` |
| Arrange overlay windows | `Ctrl+Enter` |
| Turn translation on / off | `F11` |

To uninstall, use *Settings → Apps → Forever Translator → Uninstall*. You can choose to keep your settings
for a later reinstall.

## How it works

1. **Capture.** About every 0.8 s the program grabs only the chat area of the screen. Its own overlay is
   masked out, so it never reads its own translations.
2. **Detect & recognize.** The PP-OCRv6 detector finds text lines; each line is read by a Cyrillic PP-OCRv5
   model and, for Latin-script messages, by a Latin PP-OCRv6 model; both readings are merged word by word.
   Lines already seen are cached by their glyph mask, so a typical frame costs ~70 ms plus ~30 ms per new
   line. If the ONNX models fail to load, Windows OCR is used as a fallback.
3. **Assemble.** Lines are joined into messages, channel and sender are parsed, partial and repeated
   readings are de-duplicated, and OCR artifacts are repaired.
4. **Translate.** Slang is protected, abbreviations are expanded, the message goes to the best available
   translator, and game terms are fixed up in the result.
5. **Show.** The overlay mirrors the chat and fades translations after a configurable time.

## Building from source

Requirements: Windows 10/11, Python 3.12 (64-bit).

```powershell
python -m pip install -r requirements.txt
./build.ps1    # tests → PyInstaller build → self-test → dist/ForeverTranslator.zip + dist/ForeverTranslatorSetup.exe
```

Every push is built by [GitHub Actions](.github/workflows/build.yml) with the same script.

Run from source and run the tests:

```powershell
python translator/translator.py
cd translator; python -m unittest test_core test_gemini    # set FT_ONLINE=1 to include live translator tests
```

### Project layout

| Path | What it is |
|---|---|
| `translator/translator.py` | App: capture loop, engine, overlay UI, tray icon, updater |
| `translator/core.py` | Chat parsing, OCR repair, glossary, translator clients |
| `translator/strong_ocr.py`, `translator/ocr.py` | PP-OCR (ONNX Runtime) pipeline, Windows OCR fallback, screen capture |
| `translator/wowslang.py`, `translator/slang.py` | WoW slang dictionary, protection and explanations |
| `translator/gemini.py` | Optional Gemini client with chat context |
| `translator/traymenu.py` | Custom tray menu |
| `translator/updsign.py` | Ed25519 verification of update manifests |
| `translator/installkit.py`, `installer/` | Installer, uninstaller, shortcuts, *Apps* registration |
| `translator/models/` | Bundled PP-OCR models (Apache-2.0) |
| `docs/` | User guide (Russian) and privacy policy |

### Updates

The program checks a tiny `version.json`, then a `modules.json` manifest listing every file with its SHA-256.
The manifest is signed with Ed25519 and verified against the public key built into the app; only changed
files are downloaded, checked and swapped in, and the update is applied when WoW is not in the foreground.
Publishing releases requires the private signing key, which is not part of this repository.

## Code signing

The Windows binaries are currently **not code-signed**, so SmartScreen may show "Windows protected your PC" when
you run the installer for the first time. To check that a download is genuine, compare its SHA-256 with the one
listed on the [release page](https://github.com/slavachiligin/forever-translator/releases):

```powershell
Get-FileHash .\ForeverTranslatorSetup.exe -Algorithm SHA256
```

Automatic updates are protected separately: see [Updates](#updates).

## Privacy

Forever Translator does not collect player names or chat history for itself. In short:

- chat messages to translate are sent to the translation service (Yandex, Google, MyMemory; DeepL or Gemini
  only with your own key);
- anonymous usage statistics — a random install ID, the app version and a message count, without names or
  chat text — can be turned off in the installer or in the tray menu;
- update checks contain no personal data; problem reports are sent only when you submit them.

Full text: **[docs/PRIVACY.md](docs/PRIVACY.md)**.

## License

[MIT](LICENSE). Third-party components and their licenses: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Forever Translator is a fan project and is not affiliated with or endorsed by Blizzard Entertainment.
World of Warcraft is a trademark of Blizzard Entertainment, Inc.
