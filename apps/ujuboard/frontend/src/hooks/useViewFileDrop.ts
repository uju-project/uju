import { useEffect } from "react";
import { useOpenViewFile } from "@/hooks/queries";
import { READONLY } from "@/lib/readonly";
import { isViewFile } from "@/lib/viewFile";
import { useLayoutStore } from "@/store/useLayoutStore";

/** 보드 창에 끌어다 놓은 보기 파일을 엽니다. 다른 파일은 열지 않고, 브라우저가 그 파일로 이동하는 것도 막습니다. */
export function useViewFileDrop() {
  const { mutate: open } = useOpenViewFile();
  useEffect(() => {
    if (READONLY) return;
    const onDragOver = (event: DragEvent) => {
      if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
    };
    const onDrop = (event: DragEvent) => {
      if (!event.dataTransfer?.types.includes("Files")) return;
      event.preventDefault();
      const file = [...event.dataTransfer.files].find(isViewFile);
      if (!file) return;
      useLayoutStore.getState().openSide("run");
      void file.text().then((content) => open(content));
    };
    window.addEventListener("dragover", onDragOver);
    window.addEventListener("drop", onDrop);
    return () => {
      window.removeEventListener("dragover", onDragOver);
      window.removeEventListener("drop", onDrop);
    };
  }, [open]);
}
