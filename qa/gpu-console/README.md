# Nautical GPU QA Console

A Rust terminal console for testing the Nautical integrated assistant in either Light or Full mode inside an isolated Arch WSL environment.

## Build

This crate uses only the Rust standard library and needs no Cargo project or external dependencies.

```sh
rustc --edition 2024 -O main.rs -o console
```

To run the unit tests without `/lab/nautical` or `/lab/nautical-model` present, compile the test binary into a temporary directory outside the repository.

```sh
rustc --edition 2024 --test main.rs -o /tmp/console-tests && /tmp/console-tests
```

## Usage

Run the console only after the launcher has prepared the matching local model in a network-isolated environment.

```sh
/lab/console light
/lab/console full
```

The console accepts both interactive terminal sessions and piped input for quick QA checks.

```sh
printf '/status\nWhich package owns /usr/bin/pacman?\n/quit\n' | /lab/console light
```

Color output adapts automatically to interactive terminals, Windows Terminal, pipes, `TERM=dumb`, and `NO_COLOR`.

## Commands

| Command | Action |
| --- | --- |
| `/help` | Show available commands and console limits |
| `/examples` | Show sample read-only questions |
| `/status` | Run `/lab/nautical-model status` |
| `/check` | Run `/lab/nautical-model check` |
| `/quick` | Run `/lab/nautical diagnose --quick` |
| `/clear` | Clear in-memory session history |
| `/quit` | Exit the console cleanly (`/exit` also works) |

Plain text input that does not start with `/` is sent to `/lab/nautical ask --request-stdin` over standard input using the exact JSON request schema with a short, bounded in-memory session history. Unsupported slash commands and unexpected slash arguments are rejected locally and never forwarded.

## Scope and Limitations

- The console spawns only two fixed absolute executables (`/lab/nautical` and `/lab/nautical-model`) with fixed read-only subcommands. No shell is used and no user input is passed in process arguments.
- It runs as a normal user inside a throwaway Linux namespace with a fresh ephemeral `HOME`, a subset of pacman data, Linux host facts, and installed manuals.
- There is no network access other than the local model endpoint, and no Windows files are visible.
- The console cannot approve changes, control a VM or execute shell commands. Service state, caches and startup diagnostics live in the temporary environment.
- All child output is stripped of terminal control sequences and bounded in length before display.
- Model answers can be wrong. Verify important details against installed manuals or direct checks.
- Input stays local. Keep secrets out of prompts. Terminal scrollback and operating system paging can retain data.
- The parent launcher owns the model lifetime, sandboxing, CUDA startup, readiness, and teardown. Exiting this console closes the model, terminal, and temporary home.
