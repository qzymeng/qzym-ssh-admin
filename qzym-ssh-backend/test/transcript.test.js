import test from "node:test";
import assert from "node:assert/strict";
import {
  transcript,
  foldLine,
  decodeFrame,
  summary,
} from "../src/transcript.ts";

test("tlog handles split control sequences, unicode, CR overwrites and resize", () => {
  const lines = [],
    write = transcript(0, lines, "UTC"),
    sizes = [];
  decodeFrame(
    { pos: 0, output: "中\x1b[", timing: "=80x24>3" },
    write,
    (...size) => sizes.push(size),
  );
  decodeFrame({ pos: 10, output: "32m文\r末\r\n", timing: ">5+2000>3" }, write);
  assert.deepEqual(lines, [
    { time: "00:00:00", text: "中文" },
    { time: "00:00:02", text: "末" },
  ]);
  assert.deepEqual(sizes, [[0, 80, 24]]);
});
function fold(texts) {
  const groups = [];
  texts.forEach((text, i) => foldLine(groups, { text, time: "12:00:00" }, i));
  assert.deepEqual(
    groups.flatMap((g) => g.lines.map((l) => l.text)),
    texts,
  );
  return groups;
}
test("keep progress per task and preserve every warning and ordinary line", () => {
  const waiting = " ⠋ Container qzym-ssh-backend Waiting     2.1s";
  const done = " ✔ Container qzym-ssh-backend Healthy     3.1s";
  const compose = fold([
    waiting.replace("Waiting", "Recreate"),
    waiting,
    "[+] up 1/1",
    done,
  ]);
  assert.equal(compose.length, 1);
  assert.equal(compose[0].latest.text, done);
  const git = "remote: Counting objects: 40% (2/5)";
  const groups = fold([
    waiting,
    waiting,
    done,
    waiting,
    "⚠ warning",
    git,
    git.replace("40%", "100%") + ", done.",
    git,
    git + " error",
    "x",
    "x",
  ]);
  assert.deepEqual(
    groups.map((g) => g.lines.length),
    [3, 1, 1, 2, 1, 1, 1, 1],
  );
  assert.equal(summary(groups[0]), done.trim().replace(/\s+/g, " "));
  assert.equal(groups[3].progress.percent, 100);
});
test("BuildKit repaints, downloads, apt and npm group without swallowing failures", () => {
  const groups = fold([
    "[+] Building 0.1s (1/2)",
    " => [internal] load Dockerfile 0.0s",
    "[+] Building 1.2s (2/2) FINISHED",
    " => exporting image 0.5s",
    " => ERROR building 1.0s",
    "demo  20%[==>  ] 30K",
    "demo 100%[=====] 150K",
    "Progress: [ 10%] [##..]",
    "Progress: [ 20%] [####]",
    "⠼ idealTree:app",
    "⠙ idealTree:app",
    " 1  20M  1 100k 0 0 2M 0 00:00:10 00:00:01 00:00:09 2M",
    " 5  20M  5 1M 0 0 2M 0 00:00:10 00:00:01 00:00:09 2M",
  ]);
  assert.deepEqual(
    groups.map((g) => g.lines.length),
    [4, 1, 2, 2, 2, 2],
  );
  assert.match(summary(groups[0]), /FINISHED/);
});
