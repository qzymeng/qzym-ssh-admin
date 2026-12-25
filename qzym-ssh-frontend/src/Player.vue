<script setup lang="ts">
import {
  ref,
  nextTick,
  onMounted,
  onBeforeUnmount,
  shallowRef,
  triggerRef,
} from "vue";
import { transcript, type Line } from "./transcript";
import { Terminal } from "@xterm/xterm";
import "@xterm/xterm/css/xterm.css";
import { api, duration } from "./api";
const props = defineProps<{ row: any }>(),
  box = ref(),
  playing = ref(true),
  pos = ref(0),
  limit = ref(1),
  rate = ref(1),
  error = ref("");
const full = ref(true),
  scroller = ref<HTMLElement>(),
  follow = ref(!!props.row.active),
  lines = shallowRef<Line[]>([]);
const writeLine = transcript(props.row.start, lines.value);
function newest() {
  nextTick(() => {
    if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight;
  });
}
function toggle() {
  full.value = !full.value;
  if (!full.value) {
    playing.value = true;
    seek(props.row.active ? limit.value : 0);
  } else if (follow.value) newest();
}
let rows: any[] = [],
  index = 0,
  timer: number,
  poll: number,
  closed = false,
  prev = performance.now(),
  cursor = 0,
  carry = "";
const exits = ref<{ pos: number; rc: number }[]>([]);
function append(frame: any) {
  const text = Array.from(String(frame.output));
  let pos = frame.pos,
    start = 0;
  function emit(output: string) {
    rows.push({ pos, output });
    writeLine(output, pos);
    carry += output;
    for (const match of carry.matchAll(/\x1b\]133;D;(\d+)\x07/g))
      exits.value.push({ pos, rc: Number(match[1]) });
    carry = carry.slice(carry.lastIndexOf("\x07") + 1).slice(-20);
  }
  for (const hit of String(frame.timing).matchAll(
    /([+>\]=])(\d+)(?:x(\d+))?/g,
  )) {
    const n = Number(hit[2]);
    if (hit[1] === "+") pos += n;
    else if (hit[1] === "=") rows.push({ pos, cols: n, lines: Number(hit[3]) });
    else {
      emit(text.slice(start, start + n).join(""));
      start += n;
    }
  }
  if (start < text.length) emit(text.slice(start).join(""));
  cursor = frame.id;
}
const term = new Terminal({
  disableStdin: true,
  cols: 100,
  rows: 26,
  fontSize: 13,
  scrollback: 2500,
  theme: { background: "#112333" },
});
function seek(value: number | number[]) {
  if (typeof value !== "number") return;
  term.reset();
  term.resize(100, 26);
  index = 0;
  pos.value = value;
  render();
}
function render() {
  while (index < rows.length && rows[index].pos <= pos.value) {
    const r = rows[index++];
    if (r.cols && r.lines)
      term.resize(Math.min(320, r.cols), Math.min(120, r.lines));
    else if (r.output) term.write(r.output);
  }
}
function tick() {
  const now = performance.now();
  if (playing.value && !full.value) {
    pos.value = Math.min(limit.value, pos.value + (now - prev) * rate.value);
    render();
  }
  prev = now;
}
async function load() {
  try {
    const batch = await api(
      "frames?rec=" + encodeURIComponent(props.row.rec) + "&after=" + cursor,
    );
    if (closed) return;
    batch.forEach(append);
    if (batch.length) {
      triggerRef(lines);
      if (follow.value && full.value) newest();
    }
    limit.value = Math.max(1, rows.at(-1)?.pos || 0);
    if (batch.length === 100 || props.row.active)
      poll = window.setTimeout(load, batch.length === 100 ? 10 : 1000);
  } catch (e: any) {
    error.value = e.message;
  }
}
onMounted(() => {
  term.open(box.value);
  load();
  timer = window.setInterval(tick, 60);
});
onBeforeUnmount(() => {
  closed = true;
  clearTimeout(poll);
  clearInterval(timer);
  term.dispose();
});
</script>
<template>
  <div class="line modes">
    <el-button :type="full ? 'primary' : 'default'" @click="!full && toggle()"
      >完整过程</el-button
    >
    <el-button :type="!full ? 'primary' : 'default'" @click="full && toggle()"
      >终端回放</el-button
    >
    <span class="push"></span>
    <template v-if="full"
      ><small>{{ lines.length }} 行</small>
      <template v-if="row.active"
        >跟随最新 <el-switch v-model="follow" @change="follow && newest()"
      /></template>
      <el-button link type="primary" @click="newest"
        >到底部</el-button
      ></template
    >
  </div>
  <div
    v-show="full"
    class="transcript"
    ref="scroller"
    @wheel="$event.deltaY < 0 && (follow = false)"
    @touchmove="follow = false"
  >
    <div v-if="!lines.length" class="empty">
      {{ row.active ? "等待终端输出…" : "暂无文本输出" }}
    </div>
    <div v-for="(line, i) in lines" :key="i" class="output">
      <time>{{ line.time }}</time
      ><span>{{ line.text }}</span>
    </div>
  </div>
  <div v-show="!full">
    <div ref="box" class="terminal"></div>
    <el-slider
      v-model="pos"
      :max="limit"
      :show-tooltip="false"
      @change="seek"
    />
    <div class="line">
      <el-button @click="playing = !playing">{{
        playing ? "暂停" : "继续"
      }}</el-button><el-button @click="seek(0)">重播</el-button>
      <el-button
        v-if="row.active"
        @click="
          seek(limit);
          playing = true;
        "
        >跟到最新</el-button
      >
      <code>{{ duration(pos / 1000) }} / {{ duration(limit / 1000) }}</code>
      <el-select v-model="rate" style="width: 100px"
        ><el-option
          v-for="v in [0.5, 1, 2, 4, 8]"
          :key="v"
          :label="v + '×'"
          :value="v"
      /></el-select>
    </div>
  </div>
  <p>
    {{
      error ||
      (full
        ? "每行标注首次输出的本地时间。全屏程序可切换至终端回放。"
        : "只读回放 · 按终端输出片段计时")
    }}
  </p>
  <div v-if="exits.length" class="exit-marks">
    Bash 返回状态
    <el-button
      v-for="(mark, i) in exits"
      :key="i"
      link
      :type="mark.rc ? 'danger' : 'primary'"
      @click="
        full = false;
        seek(mark.pos);
      "
      >{{ duration(mark.pos / 1000) }} · {{ mark.rc }}</el-button
    >
  </div>
</template>
<style scoped>
.modes {
  margin-bottom: 14px;
}
.exit-marks {
  max-height: 120px;
  overflow: auto;
}
.transcript {
  background: #112333;
  color: #e2eef4;
  overflow: auto;
  height: 55vh;
  font:
    14px/1.7 Consolas,
    monospace;
  padding: 14px 0;
  border-radius: 8px;
}
.output {
  display: grid;
  grid-template-columns: 86px 1fr;
  content-visibility: auto;
  contain-intrinsic-size: auto 24px;
}
.output:hover {
  background: #19384a;
}
.output time {
  color: #86cabb;
  text-align: center;
  border-right: 1px solid #345064;
  font-size: 12px;
  line-height: 24px;
  user-select: none;
}
.output span,
.empty {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  min-width: 0;
  padding: 0 12px;
}
</style>
