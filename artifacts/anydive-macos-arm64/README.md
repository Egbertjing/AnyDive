# AnyDive for Apple Silicon

[Download the macOS disk image](AnyDive-mac-arm64.dmg) · [SHA-256](AnyDive-mac-arm64.dmg.sha256) · [Source](../../anydive/)

This development build uses an ad hoc signature and has not been notarized. The image is 162,912,692 bytes. To download it from GitHub, open the DMG link and choose **Download raw file**. For a checkout, use Git LFS and run the following from the repository root.

```sh
git lfs pull --include="artifacts/anydive-macos-arm64/*.dmg"
cd artifacts/anydive-macos-arm64
shasum -a 256 -c AnyDive-mac-arm64.dmg.sha256
hdiutil verify AnyDive-mac-arm64.dmg
open AnyDive-mac-arm64.dmg
```

Drag AnyDive into Applications. Grant Accessibility for desktop input and Screen Recording for vision. Microphone access is optional. For OpenAI, set the base URL to `https://api.openai.com/v1` and enter your own API key. The default OpenAI voice model is `gpt-realtime-2.1`. The installer contains no API keys or local speech transcription model.

This build adds live captions, ordered transcription across short pauses, and voice interruption during desktop tasks. To enable spoken replies, select **Settings → Connection → Read replies aloud on this Mac**. This option is off by default. macOS may request permissions again after an ad hoc update.

To build from source, run `npm ci` and `npm run dmg:mac` in [anydive](../../anydive/) on an Apple Silicon Mac with Xcode command line tools installed.
