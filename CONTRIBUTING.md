# Contributing

A useful first check is to run the four-speaker demo on a clean installation. Report the operating system, Python, Node and FFmpeg versions, the exact step that failed, and what you expected to hear or see.

Use synthetic examples. Remove API keys, proxy details, local paths, private URLs, recordings and transcripts from logs and screenshots. Never attach your data directory.

For a code change, describe the user-visible behavior and add a regression test when practical. Run the backend tests and frontend production build described in the README. For audio changes, note how you checked timing, speaker assignment and export. State which provider-dependent steps you could not run.

## Continuous integration

The [Checks workflow](.github/workflows/checks.yml) builds the frontend and runs backend tests on pushes and pull requests. Run the network-dependent speech demo test locally before submitting changes to demo audio.
