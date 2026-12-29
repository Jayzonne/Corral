<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.png">
    <img src="docs/banner-light.png" alt="Corral: one switch for every tool a project needs" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/Jayzonne/Corral/actions/workflows/test.yml"><img src="https://github.com/Jayzonne/Corral/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache_2.0-16202b" alt="Apache 2.0 license"></a>
  <img src="https://img.shields.io/badge/platform-Windows-16202b" alt="Windows">
  <a href="https://github.com/Jayzonne/Corral/stargazers"><img src="https://img.shields.io/github/stars/Jayzonne/Corral?color=f5c738&label=stars" alt="GitHub stars"></a>
</p>

<p align="center"><b>English</b> · <a href="README.fr.md">Français</a></p>

Building a game with AI means Unreal, Blender, Claude Code, Ollama and a few dev servers, all at once. When you stop for the day, half of it keeps running, and you no longer know what belongs to what.

**Corral groups those programs by project.** Start them together, see what they use, and shut them all down with one button. They stay ordinary Windows programs with full access to your GPU: no container, no virtual machine.

> ⭐ **Is this a tool you'd use?** [Star the repository](https://github.com/Jayzonne/Corral) to help other people find it.

## See what each project costs

CPU, memory, GPU, GPU memory and disk activity, for the project, each application and each process.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/stats-dark.png">
  <img src="docs/stats-light.png" alt="Live charts of a project's CPU, memory, GPU and GPU memory">
</picture>

## Stop everything, lose nothing

**Stop** asks every window to close first. If Unreal wants to know whether to save, Corral waits for your answer. Then it ends the rest, including the background processes your AI agent left behind.

<img src="docs/closing-dark.png" alt="Corral waiting for Unreal Editor to save before it stops the project">

## Keep a copy before a risky change

A snapshot saves the project's files with a note. Restoring always creates a new folder, so nothing gets overwritten. Your project's own `.git` is never touched.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/snapshots-dark.png">
  <img src="docs/snapshots-light.png" alt="The list of snapshots of a project">
</picture>

## Let your AI set it up

Connect Claude Code, Codex or any other local MCP client, then ask: *"Set this project up in Corral."* Your agent finds the installed tools and proposes a setup. **Nothing new runs until you approve it.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/request-dark.png">
  <img src="docs/request-light.png" alt="Claude Code asks to create a project, with the full path of each program and buttons to approve or decline">
</picture>

No MCP? Any AI can write a `corral.json` in the project folder instead. [How to connect an agent](docs/ai-agents.md)

*Screenshots show sample data.*

## Install

You need Windows 10 or 11 and [Python 3](https://www.python.org/downloads/). Snapshots also need [Git for Windows](https://git-scm.com/download/win).

1. [Download Corral](https://github.com/Jayzonne/Corral/archive/refs/heads/main.zip) and unzip it where you want to keep it.
2. Double-click `Corral.bat`. The first run installs one dependency, `psutil`, in its own environment.
3. Click **New project**, paste your project's folder, then **Detect my tools**. Corral looks for Unreal Engine, Blender, Claude Code and Ollama. You can add any other program by hand.

## Also included

- **Five languages:** English, French, Spanish, German and Italian.
- **Light and dark themes**, or whichever Windows is using.
- **Quick search** with `Ctrl K` to open, start, stop or restart a project.
- **Logs** for programs that run in the background, with a filter.
- **Limits:** cap a project's CPU, or get a warning when it uses too much memory.
- **Bring in** a program you had already opened outside Corral.
- **Nothing left behind:** close Corral and everything it launched closes too, after asking about unsaved work. That also holds if Corral crashes. You can turn this off in the settings.

## Good to know

- A snapshot copies files. It does not freeze open programs, so save your work first.
- Launch your tools from Corral. Programs opened elsewhere are only stopped if you bring them in.
- Docker containers, WSL, Windows services and programs run as administrator are not covered.
- Corral separates projects so you can measure and stop them. It is not a security sandbox.
- It only listens on `127.0.0.1` and sends no data anywhere. Everything is stored in `%LOCALAPPDATA%\Corral`.

## How it works

Each project gets a Windows [Job Object](https://learn.microsoft.com/windows/win32/procthread/job-objects). A program joins it before its first instruction runs, and everything it launches joins too. Corral reads the figures for the whole job and can end it in one call. The app is two Python files and a small web interface with no framework.

## Contribute

Corral is young, and reports from real projects are the most useful help. [Open an issue](https://github.com/Jayzonne/Corral/issues) if a tool escapes, a figure looks wrong or a translation sounds off. To add a language, copy one file: see [CONTRIBUTING.md](CONTRIBUTING.md).

If Corral gave you some memory back, **[give it a star](https://github.com/Jayzonne/Corral)** ⭐

## License

[Apache 2.0](LICENSE)
