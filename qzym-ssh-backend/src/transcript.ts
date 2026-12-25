export type Line = { time: string; text: string };
export function transcript(start: number, lines: Line[], timeZone?: string) {
  let current: Line | undefined,
    escape = "",
    cr = false;
  const clock = new Intl.DateTimeFormat("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZone,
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

// Both the browser player and Node export decode tlog timing in Unicode code points.
export function decodeFrame(
  frame: { output: string; pos: number; timing: string },
  emit: (output: string, pos: number) => void,
  resize?: (pos: number, cols: number, rows: number) => void,
) {
  const text = Array.from(frame.output);
  let pos = frame.pos,
    start = 0;
  for (const hit of frame.timing.matchAll(/([+>\]=])(\d+)(?:x(\d+))?/g)) {
    const n = Number(hit[2]);
    if (hit[1] === "+") pos += n;
    else if (hit[1] === "=") resize?.(pos, n, Number(hit[3]));
    else {
      emit(text.slice(start, start + n).join(""), pos);
      start += n;
    }
  }
  if (start < text.length) emit(text.slice(start).join(""), pos);
  return pos;
}

type Progress = {
  key: string;
  percent?: number;
  done?: boolean;
  step?: boolean;
};
export type Group = {
  first: number;
  lines: Line[];
  latest: Line;
  progress?: Progress;
};

function progress(raw: string): Progress | undefined {
  if (raw.length > 2048) return;
  const text = raw.trim();
  if (
    /\b(?:err(?:or)?s?|warn(?:ing)?s?|fail(?:ed|ure)?|fatal|denied|panic|unhealthy|invalid|timeout|exception|aborted|cancelled)\b|错误|警告|失败|异常|超时|[⚠✘❌]/i.test(
      text,
    )
  )
    return;
  const docker =
    /^[⠁-⣿✔✓]\s+((?:Container|Network|Volume|Image)\s+\S+)\s+(Waiting|Recreate|Recreated|Starting|Started|Creating|Created|Pulling|Pulled|Running|Healthy|Stopping|Stopped|Removing|Removed)\s+[\d.]+s$/.exec(
      text,
    );
  if (docker) {
    return { key: "compose:" + docker[1], done: /^[✔✓]/.test(text) };
  }
  const build =
    /^\[\+\] Building [\d.]+s \((\d+)\/(\d+)\)( FINISHED)?\s*(?:\S+)?$/.exec(
      text,
    );
  if (build) return { key: "build", done: !!build[3] };
  if (/^=> .+\s+[\d.]+s$/.test(text)) return { key: "build", step: true };
  const git =
    /^((?:remote:\s*)?(?:Enumerating|Counting|Compressing|Receiving|Unpacking|Writing) objects|(?:remote:\s*)?Resolving deltas):\s*(\d{1,3})%\s+\(\d+\/\d+\)(?:,.*)?$/.exec(
      text,
    );
  if (git)
    return { key: git[1], percent: +git[2], done: /done\.?$/.test(text) };
  const apt =
    /^(Progress:|进度:)?\s*\[?\s*(\d{1,3})%\]?\s+(?:\[.*\]|Working|处理中)$/.exec(
      text,
    );
  if (apt) return { key: "apt", percent: +apt[2] };
  const wget = /^(.*?)\s*(\d{1,3})%(?:\s+\[[=>. #\-]+\]|\[=*>? *\])\s+.*$/.exec(
    text,
  );
  if (wget) return { key: "wget:" + wget[1], percent: +wget[2] };
  const curl =
    /^(\d{1,3})\s+\S+\s+\d+\s+\S+\s+\d+\s+\S+\s+\S+\s+\S+(?:\s+(?:\d+|--):(?:\d+|--):(?:\d+|--)){3}\s+\S+$/.exec(
      text,
    );
  if (curl) return { key: "curl", percent: +curl[1] };
  if (/^[⠁-⣿|/\\-]$/.test(text)) return { key: "spinner" };
  const npm =
    /^(?:[⠁-⣿|/\\-]\s+|\([#.\- ]+\)\s+[⠁-⣿|/\\-]\s+)(idealTree|reify|fetchMetadata|extract|install|buildDeps)\b/.exec(
      text,
    );
  if (npm) return { key: "npm:" + npm[1] };
}

// Keep refreshes in order. Never fold across unrecognised output or warnings.
export function foldLine(groups: Group[], line: Line, index: number) {
  const p = progress(line.text);
  const last = groups.at(-1);
  const previous = last?.progress;
  // Compose prints a final repaint header between the spinner and the status.
  if (
    last &&
    previous?.key.startsWith("compose:") &&
    !previous.done &&
    /^\[\+\] up 1\/1$/.test(line.text.trim()) &&
    last.lines.length < 4095
  ) {
    last.lines.push(line);
    return;
  }
  if (
    last &&
    p &&
    previous &&
    p.key === previous.key &&
    (!previous.done || p.step) &&
    last.lines.length < 4096 &&
    (p.key === "build" || (p.percent ?? 0) >= (previous.percent ?? 0))
  ) {
    last.lines.push(line);
    if (!p.step) {
      last.latest = line;
      last.progress = p;
    }
    return;
  }
  groups.push({
    first: index,
    lines: [line],
    latest: line,
    progress: p?.step ? undefined : p,
  });
}

export function summary(group: Group) {
  const raw = group.latest.text;
  if (group.lines.length === 1) return raw;
  if (group.progress?.key === "spinner") return "进度刷新";
  return raw.trim().replace(/\s{2,}/g, " ");
}
