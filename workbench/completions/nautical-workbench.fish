# fish completion for nautical-workbench
complete -c nautical-workbench -f

complete -c nautical-workbench -n "__fish_use_subcommand" -a "help" -d "Show help information"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "status" -d "Offline toolchain and service check"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "catalog" -d "Curated distro profiles"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "create" -d "Create local starter in empty directory"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "docker" -d "Opt-in user-session rootless Docker manager"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "aur" -d "Manual opt-in AUR PKGBUILD review"
complete -c nautical-workbench -n "__fish_use_subcommand" -a "version" -d "Show version"

complete -c nautical-workbench -n "__fish_seen_subcommand_from help" -a "status catalog create docker aur"
complete -c nautical-workbench -n "__fish_seen_subcommand_from status" -l json -d "Output JSON"

complete -c nautical-workbench -n "__fish_seen_subcommand_from catalog" -s p -l profile -r -a "development hosting audit" -d "Filter profile"
complete -c nautical-workbench -n "__fish_seen_subcommand_from catalog" -l json -d "Output JSON"

complete -c nautical-workbench -n "__fish_seen_subcommand_from create" -s t -l template -r -a "rust python web compose host-demo" -d "Starter template"

complete -c nautical-workbench -n "__fish_seen_subcommand_from docker; and not __fish_seen_subcommand_from status preflight start stop verify" -a "status" -d "Show rootless Docker user-session status"
complete -c nautical-workbench -n "__fish_seen_subcommand_from docker; and not __fish_seen_subcommand_from status preflight start stop verify" -a "preflight" -d "Check subuid/subgid and supporting binaries"
complete -c nautical-workbench -n "__fish_seen_subcommand_from docker; and not __fish_seen_subcommand_from status preflight start stop verify" -a "start" -d "Start opt-in user-session docker.service"
complete -c nautical-workbench -n "__fish_seen_subcommand_from docker; and not __fish_seen_subcommand_from status preflight start stop verify" -a "stop" -d "Stop opt-in user-session docker.service"
complete -c nautical-workbench -n "__fish_seen_subcommand_from docker; and not __fish_seen_subcommand_from status preflight start stop verify" -a "verify" -d "Verify running rootless Docker via explicit DOCKER_HOST"
complete -c nautical-workbench -n "__fish_seen_subcommand_from docker" -l json -d "Output JSON"

set -l aur_action "__fish_seen_subcommand_from aur; and not __fish_seen_subcommand_from status opt-in opt-out review diff"
complete -c nautical-workbench -n "$aur_action" -a status -d "Show AUR opt-in status"
complete -c nautical-workbench -n "$aur_action" -a opt-in -d "Record per-user AUR opt-in"
complete -c nautical-workbench -n "$aur_action" -a opt-out -d "Remove per-user AUR opt-in"
complete -c nautical-workbench -n "$aur_action" -a review -d "Inspect a PKGBUILD"
complete -c nautical-workbench -n "$aur_action" -a diff -d "Compare with the saved PKGBUILD"
complete -c nautical-workbench -n "__fish_seen_subcommand_from aur; and __fish_seen_subcommand_from review diff" -l opt-in -d "Allow this request"
complete -c nautical-workbench -n "__fish_seen_subcommand_from aur; and __fish_seen_subcommand_from review; and not __fish_seen_subcommand_from diff" -l save -d "Offer to create a private baseline"
