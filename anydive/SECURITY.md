# Privacy and limits

AnyDive starts in Preview on a fresh profile. It can draw transient labels and shapes. Proposed desktop input, opening applications, copying screenshots and recording files require switching to Control. Preview can still call a provider, capture the primary screen and use the microphone. Switching modes stops the session and persists the new preference.

In Control, exact local commands can run immediately, including clicks, literal typing, screenshots and recordings. Review the active window and focus first. Some send/delete chords, Enter and multiline text use the existing review panel even on the local route. The review panel displays the proposed text. A subset of dangerous shell patterns is blocked before a batch starts. This heuristic cannot identify all dangerous operations or input spread over multiple requests. Avoid sensitive windows and terminals. Stop ends pending work and does not undo completed actions.

Vision with DeepSeek or the official OpenAI Responses API uses screenshots only, bypassing local shortcuts, application lookup, accessibility snapshots and native button activation. The OS still requires permission to synthesize input. It cannot invoke the application launcher, file creator, clipboard capture or recording tools. The model receives a fresh image per turn. AnyDive does not compare frames in this mode. A window can move before input arrives, and repeated actions are possible. Use Preview to inspect a proposal or press Esc to stop.

Vision uses one persisted toggle for the selected provider. In Control, normal clicks, typing and sending run immediately, including Enter. Deletion markers and known destructive key combinations trigger local confirmation. An unmarked visual action can still delete data. Preview disables execution. Turn Vision off before sharing private information. Changing provider, key or OpenAI model disables Vision. Stop cancels pending work.

## Active window controls

Control matching is local. Optional sharing sends filtered active-window labels and positions alongside images. Hidden names and screenshot pixels can contain private information. Error redaction covers common tokens and configured keys on the model error path. It does not sanitize screenshots, audio, model replies or arbitrary logs.

## Custom gateways

On macOS, optional OpenAI realtime voice sends speech and up to 300 ms of preceding audio to OpenAI while the mic is active. Pausing the task leaves the mic on. Stop ends listening. Nearby speech can trigger commands. Only completed transcripts enter the command handler. On the official OpenAI visual path, validated leading movement, scrolling, sleep and annotation lines may execute before the full batch arrives. An interruption cannot undo input that already reached the OS.

Use a trusted endpoint. Providers may receive prompts, images, audio or transcripts depending on the connection. Gemini Live and MiniCPM Live can receive screen frames and microphone audio even during silence. MiniCPM uses a separate local process. Local Whisper transcription does not make a hosted vision provider local. Turn off automatic listening when undesired and stop before switching to private work.

DeepSeek starts in text-only mode. Enabling Vision authorizes main display screenshots for model requests during the current session, including previews. The model receives the request, instructions, screenshot, earlier conversation and action feedback. Control names are not sent separately. No audio is sent. Turn Vision off in the command bar to revoke the saved setting. Its manually entered key is held in memory for this session. Other provider secrets use Electron safeStorage where supported or configured environment variables. Existing provider variables can select a service even without saved preferences. For a strictly offline exercise run the Node demo. The app does not install updates from the original projects.
