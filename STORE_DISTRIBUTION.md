# Microsoft Store distribution (MSIX)

This branch prepares a second distribution channel. It must not replace or weaken the existing GitHub Setup.exe, ZIP, checksum, or GitHub-release updater.

## Distribution model

| Channel | Package | Updates | Ollama |
|---|---|---|---|
| GitHub | Existing Inno Setup EXE + portable update ZIP | Existing approval-prompted GitHub updater | Existing optional bundled official installer flow |
| Microsoft Store | Store-submitted MSIX (desktop/full-trust) | Microsoft Store manages package updates | Detect an existing local Ollama service; if absent, explain the requirement and let the user choose whether to install Ollama |

The Store build must not run the GitHub self-updater. Store package files are immutable at runtime; user settings, logs, imported alarms, and other writable data must stay in per-user data locations.

## Ollama behaviour in the Store edition

1. On first launch, check whether the local Ollama API is already responding. If it is, connect to it and keep the user's existing models.
2. If the API is not responding, check the normal per-user Ollama executable location and PATH. Do not assume that a missing API means Ollama is not installed; it may simply not be running.
3. Explain that Ollama is a separate prerequisite and show Install Ollama and Continue / retry choices. Do not download or execute an installer silently.
4. Only after the user explicitly chooses installation may the app open Ollama's official download page or start a separately reviewed installation flow. Never bundle an unverified installer or bypass its publisher signature.
5. After installation, retry the local API and show a clear status if the service is still unavailable. Model weights remain managed by Ollama and are not included in the MSIX.

Important: the current GitHub edition's PowerShell bootstrap downloads and verifies the official Ollama installer before the Inno Setup build bundles it. That installer flow must not be copied blindly into MSIX. The Store package needs a tested, user-consented dependency flow and must pass Store certification.

## Packaging architecture

- Package the existing PyInstaller Windows app as a desktop/full-trust MSIX; do not redesign the app as UWP.
- Use a dedicated Store entry point/configuration so the Store edition does not invoke the GitHub updater.
- Keep JARVIS.exe and its bundled runtime read-only; use the per-user LOCALAPPDATA JARVIS folder for persistent app data as the current app already does.
- Preserve Ollama's own installation and model directories. Do not move, delete, or duplicate model weights.
- Give the Store package its own package identity and versioning. The manifest Publisher must exactly match the verified Partner Center publisher identity; do not commit a guessed publisher.
- Store submission signing is handled by Microsoft. A locally generated test certificate may only be used for local sideload testing, never as the Store submission identity.
- Keep the GitHub release assets and updater independent.

## Release gates (none are waived)

- [ ] Confirm the app launches from an installed MSIX, not just from the unpacked build folder.
- [ ] Confirm settings, logs, imported alarm sounds, notes, history, and reminders remain writable and survive Store updates.
- [ ] Confirm an existing Ollama install is detected without reinstalling or affecting its models.
- [ ] Confirm missing Ollama produces a clear opt-in flow; cancel/retry paths work.
- [ ] Confirm the app handles Ollama installed but stopped, and Ollama unavailable, without falsely reporting it is absent.
- [ ] Confirm Store edition never downloads or installs GitHub releases.
- [ ] Test install, upgrade, repair, uninstall, and reinstall on a clean Windows user profile.
- [ ] Validate package identity, logos, capabilities, privacy disclosures, age rating, and Store certification requirements in Partner Center.
- [ ] Keep the GitHub EXE/ZIP release working and test it separately.

## Current status

This document records the agreed architecture and acceptance criteria only. It does not claim that an MSIX package has been built, tested, submitted, or approved. A Store-ready package still needs a verified publisher identity, final package assets/manifest, dedicated packaging workflow, and hands-on Windows testing.
