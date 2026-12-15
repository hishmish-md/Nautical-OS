# Component interfaces · v1

- CLI actions are typed and checked independently of model text. Inference binds to loopback at port 8787 using the OpenAI-compatible /v1/chat/completions route and model alias nautical. No arbitrary commands from the model are executed.
- The model manager supports list, status, start, stop and import. Bundled profiles are light and full. No model is a supported default.
- The graphical interface launches as nautical-ui with optional --welcome, --float, --sidebar, --settings, --diagnostics or --voice. Use nautical-theme light or nautical-theme twilight to change the session.
- The installer starts as nautical-install. Media paths under /run/archiso/bootmnt/nautical are x86_64/target.sfs, models/{light,full} and runtime/. The target root excludes the installer and all temporary users.
- System models live under /var/lib/nautical/models, isolated runtimes under /opt/nautical/runtime. Missing payloads must be disclosed and unavailable in the installer.
- No network is required to install the system. Voice recognition uses /usr/share/nautical/voice/ggml-base.en.bin.
