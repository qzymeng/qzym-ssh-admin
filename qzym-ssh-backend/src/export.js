import { pipeline } from "node:stream/promises";
import {
  decodeFrame,
  transcript,
  foldLine,
  summaryLines,
  FOLD_TAIL,
} from "./transcript.ts";

const formats = new Map([
  ["smart", "智能过程 TXT"],
  ["raw", "原始过程 TXT"],
  ["html", "完整过程 HTML"],
]);
const escape = (s) =>
  String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
const css = `body{margin:0 auto;max-width:1160px;background:#102333;color:#dfedf6;font:14px/1.7 Consolas,monospace;padding:24px 3%}h1{font:600 21px sans-serif}header{padding:16px 20px;background:#19384a;margin-bottom:20px;border-radius:10px;white-space:pre-wrap;overflow-wrap:anywhere}time{color:#8ad6c6}div,summary{white-space:pre-wrap;overflow-wrap:anywhere}summary{cursor:pointer;color:#b5efe4}details{background:#163041;padding:2px 8px;margin:4px 0;border-radius:5px}details div{padding-left:12px}small{color:#9bbacb}progress{accent-color:#5ad6bd;width:8em;height:8px}`;

function header(meta, format, zone) {
  const clock = new Intl.DateTimeFormat("sv-SE", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const start = clock.format(meta.start * 1000);
  const seconds = Math.floor(meta.duration / 1000);
  const duration = [
    Math.floor(seconds / 3600),
    Math.floor(seconds / 60) % 60,
    seconds % 60,
  ]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
  const stamp = start.replaceAll("-", "").replaceAll(":", "").replace(" ", "_");
  const filename =
    "ssh_" +
    meta.user.replace(/[^a-zA-Z0-9_-]/g, "_") +
    "_" +
    stamp +
    "_" +
    format +
    (format === "html" ? ".html" : ".txt");
  const fields = [
    ["登录用户", meta.user],
    ["来源 IP", meta.ip],
    ["终端", meta.tty],
    ["会话编号", meta.sid],
    ["录像编号", meta.rec],
    ["开始时间", start],
    [
      meta.active ? "快照截至" : "结束时间",
      clock.format(meta.start * 1000 + meta.duration),
    ],
    ["录像时长", duration],
    ["显示时区", zone],
    ["导出格式", formats.get(format)],
  ]
    .map(
      ([key, value]) =>
        key +
        "    " +
        (value ? String(value).replace(/[\x00-\x1f\x7f]/g, " ") : "未记录"),
    )
    .join("\r\n");
  const title = "SSH 终端操作记录";
  const content =
    format === "html"
      ? '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' +
        title +
        "</title><style>" +
        css +
        "</style><body><h1>" +
        title +
        "</h1><header>" +
        escape(fields) +
        "</header>\n"
      : title + "\r\n" + fields + "\r\n\r\n";
  return { filename, content: "\uFEFF" + content };
}
function text(line, content = line.text) {
  return "[" + line.time + "] " + content + "\r\n";
}
function htmlLine(line, content = line.text) {
  return "<time>" + escape(line.time) + "</time>  " + escape(content);
}
function render(group, format) {
  const { lines, latest, progress } = group;
  if (format === "raw") return lines.map((line) => text(line)).join("");
  const summaries = summaryLines(group);
  if (format === "smart") {
    if (lines.length === 1) return text(latest);
    const steps =
      progress.key === "build" && !progress.done
        ? lines.slice(lines.lastIndexOf(latest) + 1)
        : [];
    return (
      summaries
        .map((line, i) =>
          text(
            line,
            line.text + (i === 0 ? "  [合并 " + lines.length + " 行]" : ""),
          ),
        )
        .join("") + steps.map((line) => text(line)).join("")
    );
  }
  const rows = lines
    .map((line) => "<div>" + htmlLine(line) + "</div>\n")
    .join("");
  if (lines.length === 1) return rows;
  const bar =
    progress.percent === undefined
      ? ""
      : ' <progress max="100" value="' + progress.percent + '"></progress>';
  return (
    "<details><summary>" +
    summaries.map((line) => htmlLine(line)).join("<br>") +
    bar +
    " <small>展开 " +
    lines.length +
    " 行</small></summary>\n" +
    rows +
    "</details>\n"
  );
}

// Keep only the unfinished line and the current refresh group between pages.
async function* generate(call, meta, format, zone, content, check) {
  const pending = [],
    groups = [];
  const write = transcript(meta.start, pending, zone);
  let after = 0,
    count = 0;
  while (after < meta.until) {
    check();
    const frames = await call("export_frames", {
      rec: meta.rec,
      after,
      until: meta.until,
    });
    check();
    if (!frames.length) throw Error("录像已被清理，导出中断");
    for (const frame of frames) {
      if (!(frame.id > after && frame.id <= meta.until))
        throw Error("录像顺序异常");
      decodeFrame(frame, write);
      after = frame.id;
      count++;
    }
    const ready = pending.splice(
      0,
      after === meta.until ? pending.length : Math.max(0, pending.length - 1),
    );
    const parts = [];
    for (const line of ready) {
      foldLine(groups, line, 0);
      if (groups.length > FOLD_TAIL) parts.push(render(groups.shift(), format));
    }
    if (content) {
      yield content;
      content = "";
    }
    if (parts.length) yield parts.join("");
  }
  if (count !== meta.total) throw Error("录像不完整");
  for (const group of groups) yield render(group, format);
  if (format === "html") yield "</body></html>";
}

export async function exportRecording(req, res, call, db, log, valid) {
  const { rec, format, zone = "UTC" } = req.body;
  if (
    typeof rec !== "string" ||
    !/^[a-zA-Z0-9_.:-]{1,200}$/.test(rec) ||
    !formats.has(format) ||
    typeof zone !== "string" ||
    zone.length > 80
  )
    throw Error("导出参数无效");
  const actor = req.session.user;
  const { lastInsertRowid } = log.run(
    actor,
    "export",
    rec + " · " + formats.get(format),
    "导出中",
  );
  const mark = (result) =>
    db
      .prepare("UPDATE operations SET result=? WHERE id=?")
      .run(result, lastInsertRowid);
  const check = () => {
    if (
      res.destroyed ||
      !["admin", "auditor"].includes(valid(req.session)?.role) ||
      !db
        .prepare("SELECT 1 FROM sessions WHERE id=? AND expires>unixepoch()")
        .get(req.sessionID)
    )
      throw Error("登录已过期或权限已变更");
  };
  try {
    const meta = await call("snapshot", { rec });
    const { filename, content } = header(meta, format, zone);
    check();
    res.set("Content-Disposition", 'attachment; filename="' + filename + '"');
    res.set(
      "Content-Type",
      format === "html"
        ? "text/html; charset=utf-8"
        : "text/plain; charset=utf-8",
    );
    await pipeline(generate(call, meta, format, zone, content, check), res);
    mark("成功");
  } catch (e) {
    mark("失败或中断");
    if (res.destroyed || res.headersSent) {
      res.destroy();
      return;
    }
    throw e;
  }
}
