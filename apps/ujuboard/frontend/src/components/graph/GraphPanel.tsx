import { useEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D, { type ForceGraphMethods } from "react-force-graph-2d";
import { useMessages } from "@uju/board-ui/i18n";
import { useResolvedTheme } from "@uju/board-ui/theme";
import type { Graph } from "@/api/types";
import { useGraph } from "@/hooks/queries";
import { APP } from "@/lib/messages";
import { useBoardStore, useVariable } from "@/store/useBoardStore";
import {
  type DrawnEdge,
  type DrawnNode,
  edgeColor,
  edgeWidth,
  focusOn,
  PALETTES,
  paintFocus,
  paintNode,
  paintPointerArea,
} from "./paint";

/** 전체를 화면에 맞출 때의 여백(px)과 움직이는 시간(ms)입니다. */
const FIT_PADDING = 60;
const FIT_MS = 450;

/** 의존 그래프입니다. 노드의 좌표는 서버가 정합니다. 노드를 누르면 그 변수를 고릅니다. */
export function GraphPanel() {
  const t = useMessages(APP);
  const { data: graph, isLoading } = useGraph();
  const drawn = useMemo(() => (graph ? drawnGraph(graph) : null), [graph]);
  if (!drawn?.nodes.length) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        {isLoading ? t.graphLoading : t.noGraph}
      </div>
    );
  }
  return <GraphCanvas graph={drawn} />;
}

interface DrawnGraph {
  nodes: DrawnNode[];
  links: DrawnEdge[];
}

/** 캔버스에 그릴 그래프입니다. 다른 변수와 이어지지 않은 변수는 그리지 않습니다. */
function drawnGraph({ nodes, edges }: Graph): DrawnGraph {
  const connected = new Set(edges.flatMap(({ source, target }) => [source, target]));
  const drawn = new Map(
    nodes.filter(({ id }) => connected.has(id)).map((node) => [node.id, { ...node, fx: node.x, fy: node.y }]),
  );
  return {
    nodes: [...drawn.values()],
    links: edges.map(({ source, target, kind }) => ({ source: drawn.get(source)!, target: drawn.get(target)!, kind })),
  };
}

function GraphCanvas({ graph }: { graph: DrawnGraph }) {
  const container = useRef<HTMLDivElement>(null);
  const canvas = useRef<ForceGraphMethods>(undefined);
  const size = useSize(container);
  const [hovered, setHovered] = useState<string | null>(null);
  const selected = useVariable();
  const selectVariable = useBoardStore((state) => state.selectVariable);
  const palette = PALETTES[useResolvedTheme()];
  const focus = useMemo(() => focusOn(graph.links, hovered ?? selected), [graph, hovered, selected]);

  useEffect(() => {
    // 캔버스가 새 크기와 노드를 받은 뒤에 맞춥니다.
    const timer = window.setTimeout(() => canvas.current?.zoomToFit(FIT_MS, FIT_PADDING));
    return () => window.clearTimeout(timer);
  }, [graph, size]);

  return (
    <div ref={container} className="h-full overflow-hidden bg-background">
      <ForceGraph2D<DrawnNode, DrawnEdge>
        ref={canvas as never}
        {...size}
        graphData={graph}
        // 좌표가 정해져 있으므로 노드를 움직이는 계산을 하지 않습니다.
        cooldownTicks={0}
        nodeLabel={() => ""}
        nodeCanvasObject={(node, context, zoom) => paintNode(context, zoom, node, focus, selected, palette)}
        nodePointerAreaPaint={(node, color, context, zoom) => paintPointerArea(context, zoom, node, color)}
        linkColor={(edge) => edgeColor(edge as DrawnEdge, focus, palette)}
        linkWidth={(edge) => edgeWidth(edge as DrawnEdge, focus)}
        linkDirectionalArrowLength={2.4}
        linkDirectionalArrowRelPos={1}
        onRenderFramePost={(context, zoom) => focus && paintFocus(context, zoom, focus, selected, palette)}
        onNodeHover={(node) => setHovered(node?.id ?? null)}
        onNodeClick={(node) => selectVariable(node.id)}
      />
    </div>
  );
}

/** 요소의 크기(px)입니다. 크기가 바뀌면 컴포넌트를 다시 그립니다. */
function useSize(element: React.RefObject<HTMLDivElement | null>) {
  const [size, setSize] = useState({ width: 0, height: 0 });
  useEffect(() => {
    const observer = new ResizeObserver(([{ contentRect: { width, height } }]) => setSize({ width, height }));
    observer.observe(element.current!);
    return () => observer.disconnect();
  }, [element]);
  return size;
}
