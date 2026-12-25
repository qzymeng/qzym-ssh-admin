#!/usr/bin/env bash
set -eu
case "$1" in
    on|on-admin|off|status) ;;
    *) echo "用法: ai-access.sh on|on-admin|off|status [分钟]"; exit 1 ;;
esac
python3 -I - "$1" "${2:-2880}" <<'PY'
import socket,sys,json
s=socket.socket(socket.AF_UNIX)
s.connect('/var/lib/qzym-ssh/socket/agent.sock')
s.sendall(json.dumps(dict(op=sys.argv[1],data=dict(confirm='sudo',minutes=int(sys.argv[2])))).encode()+b'\n')
r=json.load(s.makefile())
print(json.dumps(r,ensure_ascii=False,indent=2))
sys.exit(int('error' in r))
PY
