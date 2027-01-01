// 의존 그래프의 캔버스에 그리는 함수와 색입니다. 길이는 그래프 좌표이고, `zoom` 으로 나누면 화면의 px 입니다.

import type { ResolvedTheme } from "@uju/board-ui/theme";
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
  strongEdge: string;
  weakEdge: string;
  dimEdge: string;
  /** 강조한 변수가 사용하는 쪽과, 그 변수를 사용하는 쪽입니다. 의존 관계 패널과 같은 색입니다. */
  uses: string;
  usedBy: string;
  /** 고른 노드와 마우스를 올린 노드입니다. `tokens.css` 의 `--primary` 와 같은 색입니다. */
  selected: string;
  hovered: string;
  node: string;
  dimNode: string;
  neighbor: string;
  label: string;
  dimLabel: string;
  focusLabel: string;
  neighborLabel: string;
}

export const PALETTES: Record<ResolvedTheme, Palette> = {
  dark: {
    strongEdge: "rgba(150, 144, 249, 0.34)",
    weakEdge: "rgba(128, 128, 128, 0.24)",
    dimEdge: "rgba(128, 128, 128, 0.07)",
    uses: "rgba(78, 201, 176, 0.9)",
    usedBy: "rgba(224, 164, 88, 0.9)",
    selected: "#9690f9",
    hovered: "rgba(150, 144, 249, 0.7)",
    node: "rgba(200, 200, 200, 0.88)",
    dimNode: "rgba(96, 96, 96, 0.7)",
    neighbor: "#e9e9e9",
    label: "#d4d4d4",
    dimLabel: "rgba(212, 212, 212, 0.78)",
    focusLabel: "#ffffff",
    neighborLabel: "#ededed",
  },
  light: {
    strongEdge: "rgba(71, 61, 184, 0.3)",
    weakEdge: "rgba(100, 100, 100, 0.26)",
    dimEdge: "rgba(100, 100, 100, 0.08)",
    uses: "rgba(14, 140, 118, 0.9)",
    usedBy: "rgba(196, 118, 24, 0.9)",
    selected: "#473db8",
    hovered: "rgba(71, 61, 184, 0.7)",
    node: "rgba(118, 130, 148, 0.62)",
    dimNode: "rgba(184, 192, 204, 0.5)",
    neighbor: "#5a6b82",
    label: "#465264",
    dimLabel: "rgba(70, 82, 100, 0.72)",
    focusLabel: "#1c2430",
    neighborLabel: "#2e3a4b",
  },
};

// =============================================================================
// 강조
// =============================================================================
/** 강조하는 노드 하나와, 그 노드와 이어진 간선과 노드입니다. */
export interface Focus {
  id: string;
  edges: DrawnEdge[];
  /** 강조하는 노드도 들어 있습니다. */
  nodes: Set<DrawnNode>;
}

/** 노드 하나의 강조입니다. 고른 노드가 없거나 그래프에 그리지 않은 노드이면 null 입니다. */
export function focusOn(edges: DrawnEdge[], id: string | null): Focus | null {
  const linked = edges.filter(({ source, target }) => source.id === id || target.id === id);
  if (id === null || linked.length === 0) return null;
  return { id, edges: linked, nodes: new Set(linked.flatMap(({ source, target }) => [source, target])) };
}

/** 강조하는 노드와 이어진 간선은 방향의 색으로, 나머지는 흐리게 그립니다. */
export function edgeColor({ source, target, kind }: DrawnEdge, focus: Focus | null, palette: Palette): string {
  if (!focus) return kind === "strong" ? palette.strongEdge : palette.weakEdge;
  if (source.id === focus.id) return palette.uses;
  return target.id === focus.id ? palette.usedBy : palette.dimEdge;
}

export function edgeWidth({ source, target, kind }: DrawnEdge, focus: Focus | null): number {
  const focused = focus !== null && (source.id === focus.id || target.id === focus.id);
  if (focused) return kind === "strong" ? 1.35 : 0.8;
  return kind === "strong" ? 0.48 : 0.22;
}

// =============================================================================
// 그리기
// =============================================================================
/** 이보다 크게 확대하면 모든 노드의 이름을 적습니다. */
const LABEL_ZOOM = 3.35;
/** 이보다 크게 확대해도 노드는 더 커지지 않습니다. 이름이 나타날 때 노드가 이름을 가리지 않습니다. */
const MAX_NODE_ZOOM = 2.1;
/** 축소해도 노드의 반지름은 화면에서 이보다 작아지지 않습니다. */
const MIN_NODE_PX = 1.7;
/** 작은 노드도 화면에서 이 반지름 안을 누르면 고릅니다. */
const POINTER_PX = 5;
const LABEL_PX = 13;
const LABEL_FONT = "Segoe UI, system-ui, sans-serif";

type Context = CanvasRenderingContext2D;

/** 이어진 간선이 많을수록 큰 반지름입니다. */
function radiusOf({ degree }: DrawnNode, zoom: number): number {
  const radius = Math.min(26, 3.4 + Math.sqrt(Math.max(1, degree)) * 1.12);
  return Math.max(radius * Math.min(zoom, MAX_NODE_ZOOM), MIN_NODE_PX) / zoom;
}

function fillCircle(context: Context, { x, y }: DrawnNode, radius: number, color: string) {
  context.beginPath();
  context.arc(x, y, radius, 0, 2 * Math.PI);
  context.fillStyle = color;
  context.fill();
}

/** 노드 아래에 이름을 적습니다. 글자의 크기는 확대해도 화면에서 같습니다. */
function paintLabel(context: Context, zoom: number, node: DrawnNode, color: string) {
  context.font = `${LABEL_PX / zoom}px ${LABEL_FONT}`;
  context.textAlign = "center";
  context.textBaseline = "top";
  context.fillStyle = color;
  context.fillText(node.id, node.x, node.y + radiusOf(node, zoom) + 2 / zoom);
}

/** 노드 하나를 그립니다. 강조하는 노드와 그 이웃은 `paintFocus` 가 맨 위에 다시 그립니다. */
export function paintNode(
  context: Context,
  zoom: number,
  node: DrawnNode,
  focus: Focus | null,
  selected: string | null,
  palette: Palette,
) {
  if (focus?.nodes.has(node)) return;
  const color = node.id === selected ? palette.selected : focus ? palette.dimNode : palette.node;
  fillCircle(context, node, radiusOf(node, zoom), color);
  if (zoom >= LABEL_ZOOM) paintLabel(context, zoom, node, focus ? palette.dimLabel : palette.label);
}

/** 노드를 누를 수 있는 영역입니다. `color` 는 라이브러리가 노드를 구별하는 색입니다. */
export function paintPointerArea(context: Context, zoom: number, node: DrawnNode, color: string) {
  fillCircle(context, node, Math.max(radiusOf(node, zoom), POINTER_PX / zoom), color);
}

/** 강조하는 노드와 그 이웃을 다른 노드와 간선 위에 그립니다. */
export function paintFocus(
  context: Context,
  zoom: number,
  focus: Focus,
  selected: string | null,
  palette: Palette,
) {
  for (const { source, target, kind } of focus.edges) {
    context.beginPath();
    context.moveTo(source.x, source.y);
    context.lineTo(target.x, target.y);
    context.strokeStyle = source.id === focus.id ? palette.uses : palette.usedBy;
    context.lineWidth = (kind === "strong" ? 1.6 : 1) / zoom;
    context.stroke();
  }
  for (const node of focus.nodes) {
    const own = node.id === focus.id ? palette.hovered : palette.neighbor;
    fillCircle(context, node, radiusOf(node, zoom), node.id === selected ? palette.selected : own);
  }
  for (const node of focus.nodes) {
    const named = node.id === focus.id || node.id === selected;
    if (!named && zoom < LABEL_ZOOM) continue;
    paintLabel(context, zoom, node, named ? palette.focusLabel : palette.neighborLabel);
  }
}
