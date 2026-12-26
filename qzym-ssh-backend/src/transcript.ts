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
  let lastPos: number, time: string;
  const make = (pos: number) => {
    if (lastPos !== pos) {
      time = clock.format(start * 1000 + pos);
      lastPos = pos;
    }
    current = { time, text: "" };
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
        if (current) current.text = current.text.replace(/.$/su, "");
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
  const { output, timing } = frame;
  const wide = /[\uD800-\uDBFF]/.test(output);
  let pos = frame.pos,
    start = 0;
  for (const hit of timing.matchAll(/([+>\]=])(\d+)(?:x(\d+))?/g)) {
    const n = Number(hit[2]);
    if (hit[1] === "+") pos += n;
    else if (hit[1] === "=") resize?.(pos, n, Number(hit[3]));
    else {
      let end = start;
      if (wide) {
        for (let i = 0; i < n && end < output.length; i++)
          end += output.codePointAt(end)! > 0xffff ? 2 : 1;
      } else end += n;
      emit(output.slice(start, end), pos);
      start = end;
    }
  }
  if (start < output.length) emit(output.slice(start), pos);
  return pos;
}

type Progress = {
  key: string;
  target?: string;
  header?: boolean;
  percent?: number;
  done?: boolean;
  step?: boolean;
};
export type Group = {
  first: number;
  lines: Line[];
  latest: Line;
  progress?: Progress;
  targets?: Map<string, { line: Line; done: boolean }>;
};

// Hold the group plus a few empty rows until we know whether a repaint follows.
export const FOLD_TAIL = 4;

function progress(raw: string): Progress | undefined {
  if (raw.length > 2048) return;
  const text = raw.trim();
  if (
    /\b(?:err(?:or)?s?|warn(?:ing)?s?|fail(?:ed|ure)?|fatal|denied|panic|unhealthy|invalid|timeout|exception|aborted|cancell?ed)\b|错误|警告|失败|异常|超时|[⚠✘❌]/i.test(
      text,
    )
  )
    return;
  const header =
    /^\[\+\]\s+(up|build|pull|down|start|stop|restart|Running)\s+\d+\/\d+(?:\s+[\d.]+s)?$/.exec(
      text,
    );
  if (header) return { key: "compose", header: true };
  const docker =
    /^[⠁-⣿✔✓]\uFE0F?\s+((?:Container|Network|Volume|Image)\s+\S+)\s+(Waiting|Recreate|Recreated|Starting|Started|Creating|Created|Pulling|Pulled|Building|Built|Running|Healthy|Stopping|Stopped|Removing|Removed|Restarting|Restarted)\s+[\d.]+s$/.exec(
      text,
    );
  if (docker) {
    return {
      key: "compose",
      target: docker[1].replace(/\s+/g, " "),
      done: /^[✔✓]/.test(text),
    };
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

function canJoin(group: Group, next: Progress, line: Line) {
  const prev = group.progress;
  if (!prev || prev.key !== next.key) return false;
  if (next.key === "compose") {
    // A completed target starting over signals a separate run. A completed
    // replica may still be repainted while other replicas are waiting.
    if (next.header) {
      if (
        prev.header &&
        group.latest.text.trim().split(/\s+/)[1] !==
          line.text.trim().split(/\s+/)[1]
      )
        return false;
      return (
        !group.targets ||
        !Array.from(group.targets.values()).every((item) => item.done)
      );
    }
    const old = group.targets?.get(next.target!);
    return (
      !old?.done ||
      next.done ||
      /\b(?:Created|Recreated|Started)\s+[\d.]+s$/.test(old.line.text)
    );
  }
  return (
    (!prev.done || next.step) && (next.percent ?? 0) >= (prev.percent ?? 0)
  );
}

function update(group: Group, line: Line, p: Progress) {
  if (p.target) {
    group.targets ??= new Map();
    group.targets.set(p.target, { line, done: !!p.done });
  }
  if (!p.step && !(p.header && group.targets)) {
    group.latest = line;
    group.progress = p;
  }
}

// Only absorb a blank separator after both sides match the same progress block.
export function foldLine(groups: Group[], line: Line, index: number) {
  const p = progress(line.text);
  if (p) {
    let offset = 1;
    while (
      offset < FOLD_TAIL &&
      groups.length >= offset &&
      /^[\s\u200b\u2800]*$/.test(groups.at(-offset)!.latest.text)
    )
      offset++;
    const last = groups.at(-offset);
    if (last && last.lines.length + offset <= 4096 && canJoin(last, p, line)) {
      if (offset > 1)
        for (const gap of groups.splice(1 - offset))
          last.lines.push(...gap.lines);
      last.lines.push(line);
      update(last, line, p);
      return;
    }
  }
  const group: Group = { first: index, lines: [line], latest: line };
  if (p && !p.step) update(group, line, p);
  groups.push(group);
}

export function summaryLines(group: Group): Line[] {
  if (group.lines.length === 1) return [group.latest];
  const latest = group.targets
    ? Array.from(group.targets.values(), (entry) => entry.line)
    : [group.latest];
  return latest.map((line) => ({
    time: line.time,
    text:
      group.progress?.key === "spinner"
        ? "进度刷新"
        : line.text.trim().replace(/\s{2,}/g, " "),
  }));
}
