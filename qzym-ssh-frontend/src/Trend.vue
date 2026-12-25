<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, watch } from "vue";
import * as ec from "echarts/core";
import { LineChart } from "echarts/charts";
import {
  TooltipComponent,
  GridComponent,
  LegendComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
ec.use([
  LineChart,
  TooltipComponent,
  GridComponent,
  LegendComponent,
  CanvasRenderer,
]);

import { api } from "./api";
const props = defineProps<{ rows: any[] }>();
const presets = [
  [3600, "1 小时"],
  [21600, "6 小时"],
  [86400, "24 小时"],
  [604800, "7 天"],
  [2592000, "30 天"],
  [0, "自定义"],
] as const;
const steps = [
  [60, "1 分钟"],
  [300, "5 分钟"],
  [900, "15 分钟"],
  [1800, "30 分钟"],
  [3600, "1 小时"],
  [10800, "3 小时"],
  [21600, "6 小时"],
  [43200, "12 小时"],
  [86400, "1 天"],
  [604800, "7 天"],
] as const;
const range = ref(86400),
  interval = ref(0),
  box = ref(),
  error = ref(""),
  caption = ref("");
const local = (time: number) =>
  new Date(time - new Date(time).getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
const from = ref(local(Date.now() - 86400000)),
  to = ref(local(Date.now()));
let chart: ec.ECharts,
  observer: ResizeObserver,
  seq = 0,
  latest = 0;
const two = (n: number) => String(n).padStart(2, "0");
function stamp(t: number, showDate = true, showTime = true) {
  const d = new Date(t * 1000);
  return [
    showDate ? two(d.getMonth() + 1) + "/" + two(d.getDate()) : "",
    showTime ? two(d.getHours()) + ":" + two(d.getMinutes()) : "",
  ]
    .filter(Boolean)
    .join(" ");
}
async function draw() {
  const serial = ++seq;
  const end = range.value
    ? Math.floor(Date.now() / 1000) + 1
    : Date.parse(to.value) / 1000;
  const start = range.value ? end - range.value : Date.parse(from.value) / 1000;
  const span = end - start;
  const step =
    interval.value || steps.find(([n]) => span / n <= 36)?.[0] || 604800;
  const offset = -new Date(start * 1000).getTimezoneOffset() * 60;
  const first = Math.floor((start + offset) / step) * step - offset;
  error.value = "";
  if (!Number.isFinite(span) || span <= 0 || start < 0 || span / step > 1500) {
    chart.clear();
    caption.value = "";
    error.value =
      span / step > 1500
        ? "间隔太小，请选择自动或更大的间隔。"
        : "请选择有效时间，结束时间须晚于开始时间。";
    return;
  }
  try {
    const rows = await api(
      "trends?" +
        new URLSearchParams({
          start: String(start),
          end: String(end),
          step: String(step),
          offset: String(offset),
        }),
    );
    if (serial !== seq) return;
    latest = Date.now();
    const points = Array.from(
      { length: Math.ceil((end - first) / step) },
      (_, i) => first + step * i,
    );
    const values = new Map(
      rows.map((r: any) => [r.type + ":" + r.bucket, r.count]),
    );
    caption.value =
      stamp(start) +
      " – " +
      stamp(end) +
      " · 每 " +
      steps.find(([n]) => step === n)?.[1] +
      " · 浏览器时间";
    chart.setOption({
      animation: false,
      tooltip: {
        trigger: "axis",
        confine: true,
        axisPointer: {
          label: {
            formatter: (p: any) =>
              stamp(Math.max(start, Number(p.value))) +
              " – " +
              stamp(Math.min(end, Number(p.value) + step)),
          },
        },
      },
      legend: { top: 0, left: "center", itemWidth: 15, itemHeight: 8 },
      grid: { left: 4, right: 4, bottom: 6, top: 56, containLabel: true },
      xAxis: {
        type: "category",
        boundaryGap: false,
        data: points.map(String),
        axisLabel: {
          hideOverlap: true,
          formatter: (v: string) =>
            stamp(
              Math.max(start, Number(v)),
              span > 86400,
              step < 86400,
            ).replace(" ", "\n"),
        },
        axisTick: { show: false },
        axisLine: { show: false },
      },
      yAxis: ["#11796f", "#bd4d2b"].map((color, i) => ({
        type: "value",
        position: i ? "right" : "left",
        name: i ? "失败" : "成功",
        nameTextStyle: { color, align: i ? "right" : "left", fontWeight: 600 },
        min: 0,
        max: ({ max }: { max: number }) => (max <= 2 ? 2 : undefined),
        splitNumber: 4,
        minInterval: 1,
        axisLabel: { color, hideOverlap: true },
        splitLine: {
          show: !i,
          lineStyle: { color: "#e1e8ee", type: "dashed" },
        },
      })),
      series: ["success", "failed"].map((key, i) => ({
        name: i ? "失败" : "成功",
        type: "line",
        yAxisIndex: i,
        z: i ? 2 : 4,
        lineStyle: { width: i ? 1.8 : 3, type: i ? "dashed" : "solid" },
        color: i ? "#e17150" : "#147b72",
        showSymbol: points.length < 90,
        symbolSize: i ? 4 : 7,
        areaStyle: { opacity: i ? 0 : 0.06 },
        data: points.map((t) => values.get(key + ":" + t) || 0),
      })),
    });
  } catch (e: any) {
    if (serial === seq) {
      chart.clear();
      error.value = e.message;
      caption.value = "";
    }
  }
}
onMounted(() => {
  chart = ec.init(box.value);
  draw();
  observer = new ResizeObserver(() => chart.resize());
  observer.observe(box.value);
});
watch([range, interval, from, to], draw);
watch(
  () => props.rows,
  () => {
    if (range.value && Date.now() - latest >= 9000) draw();
  },
);
onBeforeUnmount(() => {
  seq++;
  observer?.disconnect();
  chart?.dispose();
});
</script>
<template>
  <div class="line controls">
    <el-select
      v-model="range"
      aria-label="时间范围"
      style="width: 126px"
      size="small"
      ><el-option
        v-for="[n, label] in presets"
        :key="n"
        :value="n"
        :label="n ? '近 ' + label : label"
    /></el-select>
    <el-select
      v-model="interval"
      aria-label="统计间隔"
      style="width: 128px"
      size="small"
      ><el-option label="自动间隔" :value="0" /><el-option
        v-for="[n, label] in steps"
        :key="n"
        :value="n"
        :label="'每 ' + label"
    /></el-select>
  </div>
  <div v-if="!range" class="line dates">
    <input type="datetime-local" aria-label="开始时间" v-model="from" />至<input
      type="datetime-local"
      aria-label="结束时间"
      v-model="to"
    />
  </div>
  <small :class="{ warn: error }">{{ error || caption }}</small>
  <div ref="box" v-show="!error" style="height: 245px; margin-top: 10px"></div>
</template>
<style scoped>
.controls,
.dates {
  margin: 12px 0;
  gap: 8px;
}
.dates input {
  background: white;
  color: #33495b;
  max-width: 100%;
  border: 1px solid #dce4eb;
  border-radius: 5px;
  padding: 6px;
}
small {
  font-size: 12px;
}
.warn {
  color: #b45030;
}
</style>
