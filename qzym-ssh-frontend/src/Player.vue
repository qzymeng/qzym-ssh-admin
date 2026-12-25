<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from "vue";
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
  if (playing.value) {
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
    if (rows.length > 300000) {
      error.value = "长录像已达到浏览器回放上限";
      return;
    }
    limit.value = Math.max(1, rows.at(-1)?.pos || 0);
    if (batch.length === 100 || props.row.active)
      poll = window.setTimeout(load, batch.length === 100 ? 10 : 1800);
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
  <div ref="box" class="terminal"></div>
  <el-slider v-model="pos" :max="limit" :show-tooltip="false" @change="seek" />
  <div class="line">
    <el-button @click="playing = !playing">{{
      playing ? "暂停" : "继续"
    }}</el-button
    ><el-button @click="seek(0)">重播</el-button>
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
  <p>{{ error || "只读回放 · 按终端输出片段计时" }}</p>
  <div v-if="exits.length" style="max-height: 120px; overflow: auto">
    Bash 返回状态
    <el-button
      v-for="(mark, i) in exits"
      :key="i"
      link
      :type="mark.rc ? 'danger' : 'primary'"
      @click="seek(mark.pos)"
      >{{ duration(mark.pos / 1000) }} · {{ mark.rc }}</el-button
    >
  </div>
</template>
