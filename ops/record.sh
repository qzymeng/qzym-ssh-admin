# QZYM SSH: only interactive Bash login sessions. Never wrap scp/sftp.
case "$-" in *i*) ;; *) return 0 ;; esac
if [ -z "${BASH_VERSION:-}" ] || [ -z "${SSH_TTY:-}" ] || [ -z "${SSH_CONNECTION:-}" ] ||
   [ ! -t 0 ] || [ ! -t 1 ] || [ "${QZYM_LOGIN_DONE:-}" = "$SSH_TTY" ]; then
    return 0
fi

# Start recording before displaying anything. Only the final shell renders.
if [ -z "${QZYM_RECORDED:-}" ] && [ -r /run/qzym-ssh-record ] && [ -x /usr/bin/tlog-rec ] &&
   /usr/bin/awk -F= -v uid="$UID" '$1=="default"{enabled=$2} $1==uid{enabled=$2;exit} END{exit enabled==1?0:1}' /run/qzym-ssh-record; then
    export QZYM_RECORDED=1
    exec /usr/bin/python3 -I -B /opt/qzym-ssh/recorder.py
fi

export QZYM_LOGIN_DONE="$SSH_TTY"
if [ "${QZYM_RECORDED:-}" = 1 ]; then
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
if [ -f "/run/qzym-ssh-login/$UID" ] || { [ "$UID" = 0 ] && [ -f /etc/profile.d/90-qzym-ssh.sh.qzym-original ]; }; then
    /usr/bin/timeout -k 1s 5s /usr/bin/python3 -I -B -X utf8 /opt/qzym-ssh/dashboard.py </dev/null 2>/dev/null ||
        printf '%s\n' 'QZYM | Dashboard unavailable.'
fi
