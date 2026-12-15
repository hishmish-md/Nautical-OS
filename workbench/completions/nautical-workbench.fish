# fish completion for nautical-workbench
complete -c nautical-workbench -f

complete -c nautical-workbench -n "__fish_use_subcommand" -a "help" -d "Show help information"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "status" -d "Offline toolchain and service check"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "catalog" -d "Curated distro profiles"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "create" -d "Create local starter in empty directory"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "aur" -d "Manual opt-in AUR PKGBUILD review"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "version" -d "Show version"

complete -c nautical-workbench -n "__fish_seen_subcommand_from help" -a "status catalog create aur"
complete -c nautical-workbench -n "__fish_seen_subcommand_from status" -l json -d "Output JSON"

complete -c nautical-workbench -n "__fish_seen_subcommand_from catalog" -s p -l profile -r -a "development hosting audit" -d "Filter profile"
complete -c nautical-workbench -n "__fish_seen_subcommand_from catalog" -l json -d "Output JSON"

complete -c nautical-workbench -n "__fish_seen_subcommand_from create" -s t -l template -r -a "rust python web compose" -d "Starter template"

complete -c nautical-workbench -n "__fish_seen_subcommand_from aur; and not __fish_seen_subcommand_from status opt-in opt-out review" -a "status" -d "Show AUR opt-in status"
complete -c nautical-workbench -n "__fish_seen_subcommand_from aur; and not __fish_seen_subcommand_from status opt-in opt-out review" -a "opt-in" -d "Record per-user AUR opt-in"
complete -c nautical-workbench -n "__fish_seen_subcommand_from aur; and not __fish_seen_subcommand_from status opt-in opt-out review" -a "opt-out" -d "Remove per-user AUR opt-in"
complete -c nautical-workbench -n "__fish_seen_subcommand_from aur; and not __fish_seen_subcommand_from status opt-in opt-out review" -a "review" -d "Read-only PKGBUILD review"
complete -c nautical-workbench -n "__fish_seen_subcommand_from review" -l opt-in -d "Explicit one-shot opt-in"
