// 의존 그래프의 캔버스에 그리는 함수와 색입니다. 좌표는 그래프 좌표이고, 화면의 px 을 `zoom` 으로 나누면 그래프의 길이입니다.
//
// 변수는 작고 불투명한 점이고, 이어진 간선이 많을수록 조금 큽니다. 간선은 옅은 선이어서 모이면 흐름이 보입니다. 고른 변수와
// 그 이웃은 색으로 드러나고, 마우스를 올린 동안에는 나머지가 옅어집니다. 이름은 간선이 많은 변수부터 서로 겹치지 않는 만큼만
// 적고, 확대할수록 더 적습니다.

import { type ResolvedTheme } from "@uju/board-ui";
import type { GraphEdge, GraphNode } from "@/api/types";

/** 좌표를 고정한 노드입니다. */
export interface DrawnNode extends GraphNode {
  fx: number;
  fy: number;
}

/** 양 끝이 노드 객체인 간선입니다. `source` 가 `target` 을 사용합니다. */
export interface DrawnEdge {
  source: DrawnNode;
  target: DrawnNode;
  kind: GraphEdge["kind"];
}

// =============================================================================
// 색
// =============================================================================
/** 캔버스는 CSS 변수를 읽지 못하므로 테마마다 색을 적습니다. */
interface Palette {
  /** 캔버스 뒤의 면입니다. 강조한 점과 이름의 둘레를 이 색으로 칠해 뒤의 선과 구별합니다. */
  page: string;
  node: string;
  /** 마우스를 다른 변수에 올린 동안의 점입니다. */
  dimNode: string;
  /** 간선 색의 RGB 입니다. 투명도는 `edgeColor` 가 정합니다. */
  edgeRgb: string;
  /** 고르거나 마우스를 올린 변수입니다. 공유 스타일의 `--primary` 와 같은 색입니다. */
  focus: string;
  /** 강조한 변수가 사용하는 쪽과, 그 변수를 사용하는 쪽입니다. 의존 관계 패널과 같은 색입니다(index.css). */
  uses: string;
  usedBy: string;
  label: string;
  focusLabel: string;
}

export const PALETTES: Record<ResolvedTheme, Palette> = {
  light: {
    page: "#f4f3ef",
    node: "#99968f",
    dimNode: "#d6d3cb",
    edgeRgb: "31, 31, 41",
    focus: "#473db8",
    uses: "#0e8c76",
    usedBy: "#c47618",
    label: "#504e49",
    focusLabel: "#1f1f29",
  },
  dark: {
    page: "#121217",
    node: "#8d8e9d",
    dimNode: "#3b3c48",
    edgeRgb: "228, 226, 221",
    focus: "#9590f9",
    uses: "#4ec9b0",
    usedBy: "#e0a458",
    label: "#b7b8c2",
    focusLabel: "#f1efea",
  },
};

// =============================================================================
// 강조
// =============================================================================
/** 강조하는 노드 하나와, 그 노드와 이어진 간선과 이웃입니다. */
export interface Focus {
  node: DrawnNode;
  edges: DrawnEdge[];
  /** 강조하는 노드가 사용하는 노드와, 그 노드를 사용하는 노드입니다. */
  uses: Set<DrawnNode>;
  usedBy: Set<DrawnNode>;
}

/** 노드 하나의 강조입니다. 고른 노드가 없거나 그래프에 그리지 않은 노드이면 null 입니다. */
export function focusOn(edges: DrawnEdge[], id: string | null): Focus | null {
  const linked = edges.filter(({ source, target }) => source.id === id || target.id === id);
  if (linked.length === 0) return null;
  const outgoing = linked.filter(({ source }) => source.id === id);
  const incoming = linked.filter(({ source }) => source.id !== id);
  return {
    node: outgoing[0]?.source ?? incoming[0].target,
    edges: linked,
    uses: new Set(outgoing.map(({ target }) => target)),
    usedBy: new Set(incoming.map(({ source }) => source)),
  };
}

/**
 * 간선의 색입니다. 간선이 많은 변수에 닿는 간선일수록 옅게 그립니다. 변수 수백 개가 함께 쓰는 변수의 간선이 다른 간선만큼
 * 진하면 그 간선들이 화면을 덮습니다. 마우스를 변수에 올린 동안에는 모든 간선이 더 옅습니다. 강조한 변수의 간선은
 * `paintOverlay` 가 위에 다시 그립니다.
 */
export function edgeColor({ source, target, kind }: DrawnEdge, hovering: boolean, palette: Palette): string {
  const busiest = Math.max(source.degree, target.degree);
  const alpha = (hovering ? 0.05 : kind === "strong" ? 0.13 : 0.08) / (1 + busiest / 30);
  return `rgba(${palette.edgeRgb}, ${alpha.toFixed(3)})`;
}

// =============================================================================
// 그리기
// =============================================================================
/** 이름의 글자 크기(px)입니다. 확대해도 화면에서 같습니다. */
const LABEL_PX = 12;
const LABEL_FONT = '"Pretendard Variable", Pretendard, "Segoe UI", "Malgun Gothic", system-ui, sans-serif';
/** 간선이 `LABEL_DEGREE / zoom²` 개 이상인 변수의 이름을 적습니다. 전체가 보일 때는 간선이 많은 변수만, 확대하면 모두 적습니다. */
const LABEL_DEGREE = 12;
/** 변수가 이만큼 이하인 작은 모델은 이름을 모두 적습니다. */
const LABEL_ALL_BELOW = 60;
/** 작은 점도 화면에서 이 반지름(px) 안을 누르면 고릅니다. */
const POINTER_PX = 6;

type Context = CanvasRenderingContext2D;

/**
 * 점의 화면 반지름(px)입니다. 간선 수의 제곱근만큼 커지고, 확대는 조금만 따릅니다. 축소해도 점이 보이고, 확대해도 점이
 * 원반처럼 커지지 않습니다.
 */
function dotRadius({ degree }: DrawnNode, zoom: number): number {
  const scale = Math.min(Math.max(Math.sqrt(zoom), 0.6), 2.4);
  return Math.min((1.5 + Math.sqrt(Math.max(1, degree)) * 0.5) * scale * 0.8, 9);
}

function fillCircle(context: Context, { x, y }: DrawnNode, radius: number, color: string) {
  context.beginPath();
  context.arc(x, y, radius, 0, 2 * Math.PI);
  context.fillStyle = color;
  context.fill();
}

/** 점 하나를 그립니다. 강조하는 변수와 그 이웃, 모든 이름은 `paintOverlay` 가 맨 위에 그립니다. */
export function paintNode(context: Context, zoom: number, node: DrawnNode, hovering: boolean, palette: Palette) {
  fillCircle(context, node, dotRadius(node, zoom) / zoom, hovering ? palette.dimNode : palette.node);
}

/** 노드를 누를 수 있는 영역입니다. `color` 는 라이브러리가 노드를 구별하는 색입니다. */
export function paintPointerArea(context: Context, zoom: number, node: DrawnNode, color: string) {
  fillCircle(context, node, Math.max(dotRadius(node, zoom), POINTER_PX) / zoom, color);
}

/** 둘레를 면의 색으로 칠한 점입니다. 뒤의 선과 구별됩니다. `radius` 는 화면의 px 입니다. */
function paintRingedDot(context: Context, zoom: number, node: DrawnNode, radius: number, color: string, ring: string) {
  fillCircle(context, node, radius / zoom, color);
  context.lineWidth = 1.5 / zoom;
  context.strokeStyle = ring;
  context.stroke();
}

/** 화면에 적은 이름들의 자리를 기억해, 겹치는 이름은 적지 않습니다. */
class Labels {
  /** 적은 이름의 상자입니다(캔버스의 px): 왼쪽, 위, 오른쪽, 아래. */
  private boxes: [number, number, number, number][] = [];

  constructor(
    private context: Context,
    private zoom: number,
    private palette: Palette,
  ) {}

  /** 점 아래에 이름을 적습니다. 화면 밖이거나 먼저 적은 이름과 겹치면 적지 않습니다. `always` 이면 늘 적습니다. */
  draw(node: DrawnNode, radius: number, color: string, weight = 400, always = false) {
    const { context, zoom } = this;
    context.font = `${weight} ${LABEL_PX / zoom}px ${LABEL_FONT}`;
    const y = node.y + (radius + 3) / zoom;
    const matrix = context.getTransform();
    const width = context.measureText(node.id).width * matrix.a;
    const height = (LABEL_PX + 4) * (matrix.a / zoom);
    const left = node.x * matrix.a + matrix.e - width / 2;
    const top = y * matrix.d + matrix.f;
    const box: [number, number, number, number] = [left - 4, top - 2, left + width + 4, top + height];
    if (!always && (this.isOutside(box) || this.overlaps(box))) return;
    this.boxes.push(box);

    context.textAlign = "center";
    context.textBaseline = "top";
    // 글자의 둘레를 면의 색으로 칠합니다. 뒤에 선과 점이 있어도 읽을 수 있습니다.
    context.lineJoin = "round";
    context.lineWidth = 3 / zoom;
    context.strokeStyle = this.palette.page;
    context.strokeText(node.id, node.x, y);
    context.fillStyle = color;
    context.fillText(node.id, node.x, y);
  }

  private isOutside([left, top, right, bottom]: number[]): boolean {
    const { width, height } = this.context.canvas;
    return right < 0 || bottom < 0 || left > width || top > height;
  }

  private overlaps([left, top, right, bottom]: number[]): boolean {
    return this.boxes.some((other) => left < other[2] && right > other[0] && top < other[3] && bottom > other[1]);
  }
}

interface Overlay {
  focus: Focus | null;
  hovering: boolean;
  byDegree: DrawnNode[];
  palette: Palette;
}

/**
 * 다른 점과 선 위에 강조하는 변수의 간선과 이웃, 그리고 이름을 그립니다.
 *
 * 이름은 강조하는 변수, 그 이웃, 나머지의 차례로 적습니다. `byDegree` 는 간선이 많은 것부터 늘어놓은 모든 노드입니다.
 */
export function paintOverlay(context: Context, zoom: number, { focus, hovering, byDegree, palette }: Overlay) {
  const labels = new Labels(context, zoom, palette);
  if (focus) paintFocus(context, zoom, focus, byDegree, palette, labels);
  // 마우스를 변수에 올린 동안에는 나머지 변수의 이름을 적지 않습니다.
  if (hovering) return;
  const minDegree = byDegree.length <= LABEL_ALL_BELOW ? 0 : LABEL_DEGREE / (zoom * zoom);
  for (const node of byDegree) {
    if (node.degree < minDegree) break;
    if (node === focus?.node || focus?.uses.has(node) || focus?.usedBy.has(node)) continue;
    labels.draw(node, dotRadius(node, zoom), palette.label);
  }
}

function paintFocus(
  context: Context,
  zoom: number,
  { node: focused, edges, uses, usedBy }: Focus,
  byDegree: DrawnNode[],
  palette: Palette,
  labels: Labels,
) {
  // 약한 의존은 옅게 그립니다.
  for (const { source, target, kind } of edges) {
    context.beginPath();
    context.moveTo(source.x, source.y);
    context.lineTo(target.x, target.y);
    context.strokeStyle = source === focused ? palette.uses : palette.usedBy;
    context.globalAlpha = kind === "strong" ? 0.7 : 0.4;
    context.lineWidth = 1 / zoom;
    context.stroke();
  }
  context.globalAlpha = 1;

  const neighbors = byDegree.filter((node) => uses.has(node) || usedBy.has(node));
  const neighborRadius = (node: DrawnNode) => Math.max(dotRadius(node, zoom), 2.5);
  for (const node of neighbors) {
    const color = uses.has(node) ? palette.uses : palette.usedBy;
    paintRingedDot(context, zoom, node, neighborRadius(node), color, palette.page);
  }

  // 강조하는 변수에는 옅은 고리를 둘러, 축소한 화면에서도 어디에 있는지 보이게 합니다.
  const radius = Math.max(dotRadius(focused, zoom), 4);
  context.globalAlpha = 0.18;
  fillCircle(context, focused, (radius + 5) / zoom, palette.focus);
  context.globalAlpha = 1;
  paintRingedDot(context, zoom, focused, radius, palette.focus, palette.page);

  labels.draw(focused, radius + 5, palette.focusLabel, 600, true);
  for (const node of neighbors) labels.draw(node, neighborRadius(node), palette.focusLabel, 500);
}
