# bash completion for nautical-workbench
_nautical_workbench() {
    local cur prev words cword
    COMPREPLY=()
    cur="${COMP_WORDS[COMP_CWORD]}"
    prev="${COMP_WORDS[COMP_CWORD-1]}"

    local commands="help status catalog create docker aur version"

    if [[ ${COMP_CWORD} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands}" -- "${cur}") )
        return 0
    fi

    case "${COMP_WORDS[1]}" in
        help)
            COMPREPLY=( $(compgen -W "status catalog create docker aur" -- "${cur}") )
            ;;
        status)
            COMPREPLY=( $(compgen -W "--json --help" -- "${cur}") )
            ;;
        catalog)
            if [[ "${prev}" == "--profile" || "${prev}" == "-p" ]]; then
                COMPREPLY=( $(compgen -W "development hosting audit" -- "${cur}") )
            else
                COMPREPLY=( $(compgen -W "--profile development hosting audit --json --help" -- "${cur}") )
            fi
            ;;
        create)
            if [[ "${prev}" == "--template" || "${prev}" == "-t" ]]; then
                COMPREPLY=( $(compgen -W "rust python web compose host-demo" -- "${cur}") )
            elif [[ "${cur}" == -* ]]; then
                COMPREPLY=( $(compgen -W "--template --help" -- "${cur}") )
            else
                COMPREPLY=( $(compgen -d -- "${cur}") )
            fi
            ;;
        docker)
            if [[ ${COMP_CWORD} -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "status preflight start stop verify help" -- "${cur}") )
            else
                COMPREPLY=( $(compgen -W "--json --help" -- "${cur}") )
            fi
            ;;
        aur)
            if [[ ${COMP_CWORD} -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "status opt-in opt-out review diff help" -- "${cur}") )
            elif [[ "${COMP_WORDS[2]}" == "status" ]]; then
                COMPREPLY=( $(compgen -W "--json" -- "${cur}") )
            elif [[ "${COMP_WORDS[2]}" == "review" ]]; then
                COMPREPLY=( $(compgen -W "--opt-in --save --help" -- "${cur}") )
            elif [[ "${COMP_WORDS[2]}" == "diff" ]]; then
                COMPREPLY=( $(compgen -W "--opt-in --help" -- "${cur}") )
            fi
            ;;
    esac
}

complete -F _nautical_workbench nautical-workbench
