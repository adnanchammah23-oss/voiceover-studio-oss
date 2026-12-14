# Voiceover Studio

Dub a Portuguese interview into English while keeping each speaker distinct. Run the editor locally, correct the bilingual transcript, merge misidentified speakers, and adjust the balance between dialogue and the original soundtrack before exporting an MP4.

This is a single-user prototype. The editor runs on your machine. Speech and translation services can process content remotely.

## Try the four-speaker demo

Use Python 3.12, Node.js 22.12+ with npm, and FFmpeg with ffprobe. On macOS you can run `./run-mac.command` with these tools on your PATH. For macOS or Linux, run the following from the project root.

```sh
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements-core.txt
(cd frontend && npm ci && npm run build)
backend/.venv/bin/python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and choose the four-speaker demo. It needs no provider keys but uses an internet connection for speech generation. Select a transcript line to seek, edit the translation, regenerate changed voices and listen to the mix. Try merging two speakers and undoing the merge before export.

## Dub your own recording

1. Check provider pricing and add Deepgram and Fish Audio keys in Settings. The app requests Nova-3 and `s2.1-pro-free`. Model access and charges depend on your accounts.
2. Start with a short MP4 you have permission to process. Review the speaker labels and transcript before generating audio.
3. Choose stock voices or use reference audio only with the speaker’s explicit permission. Set **Start From** to skip an intro. Each project remembers its own timestamp.
4. Listen for overlapping dialogue and check the original audio level. Export only after reviewing the translated speech.

## Privacy and storage

- Keep the server on loopback. It has no user authentication. Use a trusted computer and browser profile.
- The browser saves keys and proxy settings in local storage. The local backend forwards keys to the corresponding services. Clear site data to remove browser settings.
- Audio goes to Deepgram. Fish Audio receives synthesis text and may receive voice samples. Translation can send transcript text to Google. The demo uses gTTS. URL imports contact the source site.
- For optional Argos translation, install `backend/requirements.txt` instead of the core file. Language models may download on first use. Online translation can still be used as a fallback.
- Project files, recordings and SQLite state live in `data/`. Keep this directory private. Clearing browser storage does not remove these files.

## Development

Run `backend/.venv/bin/python -m pytest backend -q` from the root. The demo test needs FFmpeg and network access. For live frontend edits, run `npm run dev` in `frontend` alongside the backend. Rebuild the frontend and restart the backend before checking the production UI.

See [contributing](CONTRIBUTING.md) and the [MIT license](LICENSE). The license covers this code. Third-party services, voices, models and media have their own terms.
