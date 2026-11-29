# VoiceLink tests

## Python inference server

From the repository root, in a Python 3.11 virtual environment, run:

```sh
python -m pip install -r server/requirements.txt pytest httpx
pytest tests/server -q
```

The `server-tests` CI job runs the same commands on Ubuntu. FastAPI's in-process
client exercises startup, shutdown, Kokoro PCM framing and Qwen3 voice profiles.
Fake inference backends supply audio so the tests can check word timing and
runaway retries on a CPU. Hugging Face runs offline and voice files live in
pytest's temporary directory. Use `-rx` to see the reasons for expected failures.

## Frontend setup logic

From `gui/`, run `npm ci` and `npm test`. Vitest covers the Setup and Qwen3
CUDA PyTorch decisions, runtime package checks, network retries and error
messages. The tests run in Node without a GPU, Python installation or Tauri.
The CI build runs them immediately after installing frontend dependencies.

## Rust app logic

The Windows build job compiles the SAPI DLLs and frontend assets, then runs
`cargo test --locked --release --lib --features tauri/custom-protocol` from
`gui/src-tauri/`. The tests share the release dependency cache with the Tauri
build. They exercise config compatibility, install markers, cache paths, tier
readiness, removal selection, voice IDs, error messages, size and log formatting.

Filesystem tests create disposable data directories. The removal tests use real
Windows file symlinks so canonicalizing a snapshot entry resolves to its blob.
The runner must allow symlink creation. A regression test checks that removal
leaves other models published by Qwen (e.g. Qwen2.5) alone. No test launches the
app, contacts a server, reads an installed config or edits the registry.

## Windows installer

**CI only.** `installer/smoke.ps1` installs and uninstalls real software, changes
machine-wide voice and COM registrations, and invokes installer hooks that can stop
running applications. Run it only on a disposable Windows runner. It requires
`CI=true` or the explicit `-IAmCI` switch.

On PRs to main and pushes to main, the CI build compiles both SAPI DLLs and
packages the GUI. The dependent `installer-test` job downloads that exact
installer onto a fresh x64 Windows runner and checks:

| Layer | Coverage |
| --- | --- |
| Fresh install | Silent install to a custom directory, uninstall metadata, bundled files and both COM registry views. |
| Voice discovery and speech | 64-bit and 32-bit Windows PowerShell enumerate the 11 built-in voices through System.Speech and SAPI.SpVoice. Each process synthesizes through a VoiceLink voice to a WAV. A loopback Python stub serves framed Kokoro PCM. The test checks duration and RMS without downloading a model. |
| Uninstall | Removal of uninstall metadata, CLSIDs, and all VoiceLink classic and OneCore tokens in both registry views. |
| Upgrade | Install the latest stable release, verify its version, install the PR build over it, then repeat the registration, speech and cleanup checks. Matching release and build versions produce an explicit skip. |

The Actions job summary shows the result and evidence for each step.
