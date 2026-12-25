# QZYM SSH: only interactive Bash login sessions. Never wrap scp/sftp.
if [ -n "${BASH_VERSION:-}" ] && [ "${QZYM_RECORDED:-}" = 1 ] && [ -t 0 ]; then
    # OSC 133 completion markers: exit codes without command text or keystrokes.
    qzym_status() {
        local rc=$?
        if [ "${qzym_started:-}" = 1 ]; then
            printf '\033]133;D;%d\007' "$rc"
        fi
        qzym_started=1
        return "$rc"
    }
    PROMPT_COMMAND="qzym_status${PROMPT_COMMAND:+; $PROMPT_COMMAND}"
fi
if [ -n "$BASH_VERSION" ] && [ -n "$SSH_TTY" ] && [ -n "$SSH_CONNECTION" ] &&
   [ -z "$QZYM_RECORDED" ] && [ -r /run/qzym-ssh-record ] && [ -t 0 ] && [ -x /usr/bin/tlog-rec ] &&
   /usr/bin/awk -F= -v uid="$UID" '$1=="default"{enabled=$2} $1==uid{enabled=$2;exit} END{exit enabled==1?0:1}' /run/qzym-ssh-record; then
    case "$-" in
        *i*) export QZYM_RECORDED=1
             exec /usr/bin/tlog-rec --writer=journal --log-input=off --log-output=on -- /bin/bash -l ;;
    esac
fi
