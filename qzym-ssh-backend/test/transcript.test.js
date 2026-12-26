import test from "node:test";
import assert from "node:assert/strict";
import {
  transcript,
  foldLine,
  decodeFrame,
  summaryLines,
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

test("frame boundaries preserve Unicode, terminal controls and backspace by code point", () => {
  for (const glyph of ["x", "中", "🚀", "𠀀"]) {
    const raw = "前\x1b[32m" + glyph + "\b后\x1b]0;title\x07\r\n" + glyph;
    const points = Array.from(raw);
    for (let n = 0; n <= points.length; n++) {
      const lines = [], chunks = [];
      const write = transcript(0, lines, "UTC");
      const end = decodeFrame({ output: raw, pos: 0, timing: ">" + n + "+7" }, (text, pos) => {
        chunks.push([text, pos]);
        write(text, pos);
      });
      assert.equal(end, 7);
      assert.equal(chunks[0][0], points.slice(0, n).join(""));
      assert.equal(chunks.map(([s]) => s).join(""), raw);
      assert.deepEqual(lines.map(l => l.text), ["前后", glyph], glyph + " split " + n);
    }
  }
});

test("629660b / 6e07fbf: interleaved repaints retain originals, last status per target and warnings", () => {
  for (let count = 1; count <= 8; count++) {
    for (let gap = 0; gap <= 3; gap++) {
      const waiting = Array.from({ length: count }, (_, i) => "⠋ Container c" + i + " Waiting 0.1s");
      const done = waiting.map(s => s.replace("⠋", "✔").replace("Waiting", "Healthy"));
      const blank = ["", " ", "\u2800"].slice(0, gap);
      const source = [...waiting, ...done.toReversed()].flatMap(s => [...blank, s]);
      const groups = fold(["[+] up 0/" + count, ...source, "=> ERROR failed 1.0s", ...waiting]);
      assert.equal(groups.length, 3);
      assert.deepEqual(summaryLines(groups[0]).map(l => l.text), done);
      assert.equal(groups[1].latest.text, "=> ERROR failed 1.0s");
    }
  }
});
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
  assert.equal(
    summaryLines(groups[0])[0].text,
    done.trim().replace(/\s+/g, " "),
  );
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
  assert.match(summaryLines(groups[0])[0].text, /FINISHED/);
});

test("Compose refresh gaps, headers and interleaved containers preserve the source order", () => {
  const a = "⠋ Container backend Recreate 0.1s",
    b = "⠇ Container worker Starting 0.2s";
  const endA = "✔ Container backend Healthy 16.3s",
    endB = "✔ Container worker Started 1.4s";
  const groups = fold([
    "[+] up 0/2",
    a,
    "",
    b,
    "  ",
    "[+] up 1/2",
    endB,
    "",
    "",
    a.replace("Recreate", "Waiting"),
    "\u2800",
    "[+] up 2/2",
    endA,
    endB,
    "",
    "发布成功",
  ]);
  assert.equal(groups.length, 3);
  assert.deepEqual(
    summaryLines(groups[0]).map((l) => l.text),
    [endA, endB],
  );
  assert.equal(groups[1].latest.text, "");
  assert.equal(groups[2].latest.text, "发布成功");
});

test("only matching progress absorbs blank rows; warning and command boundaries remain visible", () => {
  const a = "⠋ Container backend Recreate 0.1s";
  for (const separator of [
    "root# echo ok",
    "⚠ Warning: wait",
    "✘ Container backend Error 0.2s",
    "=> ERROR failed to build 0.2s",
    "fatal: denied",
    "⠙ Container backend Unhealthy 0.2s",
  ]) {
    assert.equal(fold([a, "", separator, "", a]).length, 5);
  }
  assert.equal(
    fold(["Counting objects: 10% (1/10)", "", "Counting objects: 20% (2/10)"])
      .length,
    1,
  );
  assert.equal(fold([a, "", "Counting objects: 20% (2/10)"]).length, 3);
});
