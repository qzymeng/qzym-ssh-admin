#!/usr/bin/env bash
set -eu
case "${1:-}" in
    on|on-admin|off|status) ;;
    *) echo "用法: qzym-ai-access status | on|on-admin [分钟] [用户名] | off [用户名]"; exit 1 ;;
esac
python3 -I - "$@" <<'PY'
import socket,sys,json
def call(op,data):
    with socket.socket(socket.AF_UNIX) as s:
        s.connect('/var/lib/qzym-ssh/socket/agent.sock')
        s.sendall(json.dumps(dict(op=op,data=data)).encode()+b'\n')
        result=json.load(s.makefile())
    if "error" in result:
        sys.exit(result["error"])
    return result["data"]

op=sys.argv[1]
if op=="status":
    result=call(op,{})
elif op=="off":
    name=sys.argv[2] if len(sys.argv)>2 else "ai-readonly"
    item=next((x for x in call("status",{})["items"] if x["username"]==name),None)
    if item is None:
        sys.exit("找不到授权，请通过 status 确认用户名")
    result=call("grant."+op,dict(id=item["id"],allowAdmin=True))
else:
    minutes=int(sys.argv[2]) if len(sys.argv)>2 else 2880
    name=sys.argv[3] if len(sys.argv)>3 else ""
    result=call("grant."+op,dict(minutes=minutes,usernames=[name],confirm="sudo",allowCustom=True,allowAdmin=True))
print(json.dumps(result,ensure_ascii=False,indent=2))
PY
