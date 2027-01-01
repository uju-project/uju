import { useEffect, useRef } from "react";
import { LineChart, type LineSeriesOption } from "echarts/charts";
import {
  GridComponent,
  type GridComponentOption,
  LegendComponent,
  type LegendComponentOption,
  MarkLineComponent,
  TooltipComponent,
  type TooltipComponentOption,
} from "echarts/components";
import { type ComposeOption, type ECharts, init, use } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { type ResolvedTheme, useResolvedTheme } from "@uju/board-ui/theme";
import type { ChartSeries } from "@/api/types";

use([LineChart, GridComponent, LegendComponent, MarkLineComponent, TooltipComponent, CanvasRenderer]);

type Option = ComposeOption<LineSeriesOption | GridComponentOption | LegendComponentOption | TooltipComponentOption>;

/** 시계열의 선 차트입니다. 가로축은 월 단위의 시점입니다. */
export function TimeSeriesChart({ x, series }: { x: number[]; series: ChartSeries[] }) {
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<ECharts>(null);
  const theme = useResolvedTheme();

  useEffect(() => {
    const created = init(container.current!);
    chart.current = created;
    const observer = new ResizeObserver(() => created.resize());
    observer.observe(container.current!);
    return () => {
      observer.disconnect();
      created.dispose();
    };
  }, []);

  useEffect(() => {
    chart.current!.setOption(chartOption(x, series, theme), { notMerge: true, lazyUpdate: true });
  }, [x, series, theme]);

  return <div ref={container} className="size-full" />;
}

// =============================================================================
// 차트의 모양
// =============================================================================
interface Palette {
  text: string;
  /** 숨긴 계열과 쓸 수 없는 버튼입니다. */
  faint: string;
  grid: string;
  /** 0 의 가로선입니다. */
  zero: string;
  pointer: string;
  tooltip: { background: string; border: string; text: string };
  /** 계열의 색입니다. 차례는 두 테마가 같습니다. */
  lines: string[];
}

/** 캔버스는 CSS 변수를 읽지 못하므로 테마마다 색을 적습니다. */
const PALETTES: Record<ResolvedTheme, Palette> = {
  dark: {
    text: "rgba(220, 230, 242, 0.7)",
    faint: "rgba(142, 154, 170, 0.4)",
    grid: "rgba(142, 154, 170, 0.16)",
    zero: "rgba(190, 200, 214, 0.55)",
    pointer: "rgba(156, 220, 254, 0.35)",
    tooltip: { background: "#1b222d", border: "#3b4658", text: "#e6edf5" },
    lines: [
      "#4fc1ff", "#4ec9b0", "#d7ba7d", "#c586c0", "#f48771",
      "#b5cea8", "#9cdcfe", "#ce9178", "#569cd6", "#d16969",
    ],
  },
  light: {
    text: "#475569",
    faint: "#cbd5e1",
    grid: "rgba(100, 116, 139, 0.18)",
    zero: "rgba(71, 85, 105, 0.5)",
    pointer: "#60a5fa",
    tooltip: { background: "#ffffff", border: "#cbd5e1", text: "#1e293b" },
    lines: [
      "#0070c1", "#0e8c76", "#a86f0b", "#a335c4", "#d14b3a",
      "#4d8a1f", "#2f6fd6", "#b8562b", "#1f5fa8", "#b0283a",
    ],
  },
};

/** 가로축 눈금의 간격(월)입니다. 눈금이 `MAX_TICKS` 개를 넘지 않는 가장 작은 간격을 씁니다. */
const TICK_STEPS = [1, 2, 3, 6, 12, 24, 36, 60, 120, 240, 600];
const MAX_TICKS = 8;

const LEGEND_LETTERS = 30;
const shortened = (name: string) => (name.length > LEGEND_LETTERS ? `${name.slice(0, LEGEND_LETTERS - 3)}...` : name);

function chartOption(x: number[], series: ChartSeries[], theme: ResolvedTheme): Option {
  const color = PALETTES[theme];
  const step = TICK_STEPS.find((months) => x.length / months <= MAX_TICKS) ?? 1200;
  const onStep = (index: number) => index % step === 0;
  const legend = series.length > 1;
  return {
    animation: false,
    color: color.lines,
    // containLabel 은 축의 숫자가 잘리지 않을 만큼 여백을 더합니다.
    grid: { left: 8, right: 18, top: legend ? 46 : 24, bottom: 36, containLabel: true },
    tooltip: {
      trigger: "axis",
      confine: true,
      backgroundColor: color.tooltip.background,
      borderColor: color.tooltip.border,
      textStyle: { color: color.tooltip.text, fontSize: 12 },
      axisPointer: { type: "line", lineStyle: { color: color.pointer } },
    },
    legend: {
      show: legend,
      type: "scroll",
      top: 8,
      left: 8,
      right: 8,
      icon: "circle",
      itemGap: 12,
      itemWidth: 7,
      itemHeight: 7,
      formatter: shortened,
      tooltip: { show: true },
      textStyle: { color: color.text, fontSize: 11 },
      inactiveColor: color.faint,
      inactiveBorderColor: color.faint,
      pageIconColor: color.text,
      pageIconInactiveColor: color.faint,
      pageIconSize: 11,
      pageTextStyle: { color: color.text, fontSize: 11 },
    },
    xAxis: {
      type: "category",
      name: "t",
      nameLocation: "middle",
      nameGap: 24,
      nameTextStyle: { color: color.text },
      data: x,
      boundaryGap: false,
      axisLine: { lineStyle: { color: color.grid } },
      axisTick: { interval: onStep },
      axisLabel: { color: color.text, interval: onStep, hideOverlap: true },
    },
    yAxis: {
      type: "value",
      scale: true,
      splitLine: { lineStyle: { color: color.grid } },
      axisLabel: { color: color.text },
    },
    series: series.map(({ name, values }, i) => ({
      name,
      type: "line",
      smooth: true,
      showSymbol: false,
      lineStyle: { width: i === 0 ? 2.4 : 1.8 },
      emphasis: { focus: "series", lineStyle: { width: 3 } },
      data: values,
      // 0 의 가로선은 첫 계열에 한 번만 긋습니다.
      markLine: i === 0 ? zeroLine(color.zero) : undefined,
    })),
  };
}

function zeroLine(color: string): LineSeriesOption["markLine"] {
  return {
    silent: true,
    symbol: "none",
    lineStyle: { color, width: 1 },
    label: { show: false },
    data: [{ yAxis: 0 }],
  };
}
