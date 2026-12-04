# Loaded by interactive Bash after a confirmed Manager installation.
if [[ $- == *i* ]] && [[ $(type -t rpicam-hello) == file ]]; then
    function rpicam-hello {
        if [[ ! -x /usr/lib/transcend-ecm-terminal/terminal-hello ]]; then
            command rpicam-hello "$@"
        else
            /usr/lib/transcend-ecm-terminal/terminal-hello "$(type -P rpicam-hello)" "$@"
        fi
    }
fi


if [[ $- == *i* ]] && [[ $(type -t libcamera-hello) == file ]]; then
    function libcamera-hello {
        local legacy modern
        legacy=$(type -P libcamera-hello)
        modern=$(type -P rpicam-hello)
        if [[ -x /usr/lib/transcend-ecm-terminal/terminal-hello && -n $modern && $legacy -ef $modern ]]; then
            /usr/lib/transcend-ecm-terminal/terminal-hello "$modern" "$@"
        else
            command libcamera-hello "$@"
        fi
    }
fi
