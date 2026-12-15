# Try the models on the prepared GPU

Close any open Nautical VM on the prepared Windows computer. Open **Details → Workspace → GPU Console.cmd** from File Explorer. Press **L** for the 3B Light model, **F** for 7B Full or **X** to cancel. The launcher uses the physical NVIDIA GPU through the private Arch WSL environment. It can take several minutes to check the weights and start vLLM.

Try “What is a Linux process group? Give a short example.” for an offline reference. Type `/clear` before changing topics. Then try “Suggest two short names for a Rust workspace for weather data.” for a generated response. The console keeps recent turns for follow-up questions. Light carried part of a previous answer into one unrelated question during testing. Review generated advice against the installed manual before acting on it.

| Command | Purpose |
| --- | --- |
| `/examples` | Show sample questions |
| `/status` | Check the provider, health, context and memory |
| `/check` | Run short synthetic compatibility checks |
| `/quick` | Collect local readings inside the temporary Linux environment |
| `/clear` | Clear recent questions and answers from the console's memory |
| `/quit` | Close the model, discard temporary state and release GPU resources |

The console offers the prepared Light and Full models only. To try a private Colab export, use **Models → Import an existing model** on installed Nautical after verifying the export.

The model stays loaded until you leave. This foreground session has no idle timer. `/clear` leaves the temporary manual index and terminal scrollback intact. Use `/quit` and reopen the console for a fresh temporary home. The installed Nautical desktop has a separate idle timer.

System readings describe the WSL session, including Linux kernel counters and the builder's package list. They cannot tell you what is installed inside a separate VM or on your Windows or Arch disks. A missing service is common here. The session has no external network, approval commands or access to your Windows home. Use the VM to try desktop administration and approvals.

Keep secrets out of questions and scrollback. The session uses a temporary home and memory-backed files. Operating system paging and terminal history may persist. Checking the release folder authenticates its launcher and support files. The underlying builder, its runtime and the installed VM disk remain separate local dependencies.

If the model cannot load, close other GPU-heavy programs or try Light. If WSL lacks working GPU support, use the disposable desktop and its CPU model. Do not disable verification or increase memory limits to resolve an integrity error.

## Provisioning on the dedicated Arch WSL builder

This optional console belongs to the prepared preview host. It is separate from the ISO packages. Use the same trusted source and release work tree you used to create and verify the image pair. First provision the unprivileged shipyard account, preview directory, matching GPU runtime and WSL driver integration. The builder requires bubblewrap, iproute2, util-linux, jq, curl, python, libarchive, gnupg and Rust.

As the regular builder user, compile the Rust front end to a new private directory.

```bash
dir=$(mktemp -d "$HOME/console.XXXXXX")
rustc --edition 2024 --test qa/gpu-console/main.rs -o "$dir/check"
"$dir/check"
rustc --edition 2024 -O qa/gpu-console/main.rs -o "$dir/console"
```

Have the builder administrator review the source and resulting binary first. Use the full independently recorded signing fingerprint and two absolute paths. The trusted work tree and the destination must share a filesystem with hard-link support. The command refuses to replace an existing setup.

```bash
bash qa/gpu-preview/prepare.sh "$FINGERPRINT" "$NAUTICAL_WORK" "$TRUSTED_CONSOLE"
```

The helper checks the signed pair metadata, matching assistant and runtime manager packages, and selected GPU file digests. It installs the packaged executables, a minimal configuration and immutable-by-user links to the chosen exports. The shared vLLM runtime at `/opt/nautical/runtime` is a separate prerequisite. The prepared driver cache and WSL integration may need reprovisioning after operating system or driver changes.

The launcher creates a new PID, network, IPC, UTS and mount environment as an ordinary user. Loopback exists only inside that namespace. The visible Linux tools and manuals, package database, GPU runtime and selected weights are read-only. WSL GPU access uses `/dev/dxg`. The CLI uses its built-in defaults with package actions disabled and an empty service allowlist. The [Rust console](../gpu-console/README.md) has no approval subcommand. The session uses a manual foreground provider because the temporary environment has no systemd user manager. A shared lock keeps previews and the console from competing for the same WSL memory.

For a direct test as shipyard, run `bash /opt/nautical/gpu-console/start.sh light`. To make the Windows entry point, copy `GPU Console.cmd` with CRLF line endings into the optional signed workspace directory before sealing the delivery folder.
