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
const props = defineProps<{ rows: any[] }>();
const box = ref(),
  hours = () =>
    Array.from(
      { length: 24 },
      (_, i) => Math.floor(Date.now() / 3600000) - 23 + i,
    );
let chart: ec.ECharts, observer: ResizeObserver;
function draw() {
  const range = hours();
  chart?.setOption({
    animation: false,
    tooltip: { trigger: "axis" },
    legend: { right: 0, top: 4, bottom: "auto", icon: "circle", itemWidth: 8 },
    grid: { left: 36, right: 18, bottom: 28, top: 48 },
    xAxis: {
      type: "category",
      boundaryGap: false,
      data: range.map((n) => new Date(n * 3600000).getHours() + ":00"),
      axisTick: { show: false },
      axisLine: { show: false },
    },
    yAxis: {
      type: "value",
      minInterval: 1,
      splitLine: { lineStyle: { color: "#e9eef5", type: "dashed" } },
    },
    series: ["success", "failed"].map((key, i) => ({
      name: i ? "失败" : "成功",
      type: "line",
      color: i ? "#e17150" : "#147b72",
      smooth: 0.22,
      symbolSize: 5,
      areaStyle: { opacity: 0.05 },
      data: range.map(
        (h) =>
          props.rows.find((r) => r.type === key && r.hour === h)?.count || 0,
      ),
    })),
  });
}
onMounted(() => {
  chart = ec.init(box.value);
  draw();
  observer = new ResizeObserver(() => chart.resize());
  observer.observe(box.value);
});
watch(() => props.rows, draw);
onBeforeUnmount(() => {
  observer?.disconnect();
  chart?.dispose();
});
</script>
<template><div ref="box" style="height: 228px"></div></template>
