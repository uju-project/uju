import { Maximize, X } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { APP } from "@/lib/messages";
import { type Dock, useLayoutStore } from "@/store/useLayoutStore";
import { IconButton } from "./ui/icon-button";

/** 패널 머리의 오른쪽 끝에 두는 버튼입니다. 패널을 넓히거나 닫습니다. 가운데 패널은 닫지 않습니다. */
export function PanelActions({ panel }: { panel: "center" | Dock }) {
  const t = useMessages(APP);
  const { maximized, toggleMaximized, closeDock } = useLayoutStore();
  const wide = maximized === panel;
  return (
    <>
      <IconButton
        label={wide ? t.restorePanel[panel] : t.widenPanel[panel]}
        pressed={wide}
        onClick={() => toggleMaximized(panel)}
      >
        <Maximize />
      </IconButton>
      {panel !== "center" && (
        <IconButton label={t.closePanel[panel]} onClick={() => closeDock(panel)}>
          <X />
        </IconButton>
      )}
    </>
  );
}
