export type Line = { time: string; text: string };
export function transcript(start: number, lines: Line[]) {
  let current: Line | undefined,
    escape = "",
    cr = false;
  const clock = new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const make = (pos: number) => {
    const ms = start * 1000 + pos;
    current = { time: clock.format(ms), text: "" };
    lines.push(current);
    return current;
  };
  // Keep escape state across frames. Output is rendered by Vue as text only.
  return (raw: string, pos: number) => {
    for (const c of raw) {
      if (escape) {
        if (escape === "esc") {
          escape =
            c === "["
              ? "csi"
              : "]P^_".includes(c)
                ? "string"
                : "()*+".includes(c)
                  ? "one"
                  : "";
        } else if (
          escape === "one" ||
          (escape === "csi" && /[@-~]/.test(c)) ||
          c === "\x07" ||
          (escape === "end" && c === "\\")
        )
          escape = "";
        else if (c === "\x1b") escape = "end";
        else if (escape === "end") escape = "string";
        continue;
      }
      if (c === "\x1b") {
        escape = "esc";
        continue;
      }
      if (c === "\n") {
        if (!current) make(pos);
        current = undefined;
        cr = false;
        continue;
      }
      if (c === "\r") {
        cr = true;
        continue;
      }
      if (c === "\b") {
        if (current) current.text = current.text.slice(0, -1);
        continue;
      }
      if (c < " " && c !== "\t") continue;
      if (cr && current?.text) current = undefined;
      cr = false;
      const line = current || make(pos);
      line.text += c;
    }
  };
}
