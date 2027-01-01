import { useRef } from "react";
import { useMutation } from "@tanstack/react-query";
import { Download, FolderOpen } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { StatusBox } from "@/components/StatusBox";
import { Button } from "@/components/ui/button";
import { useOpenViewFile } from "@/hooks/queries";
import { downloadViewFile, VIEW_FILE_SUFFIX } from "@/lib/viewFile";
import { useVariable } from "@/store/useBoardStore";
import { RUN } from "./messages";

/** 보기 파일을 저장하고 엽니다. 보기 파일은 실행 입력과 고른 변수를 다른 사람에게 줄 때 씁니다. */
export function ViewFileButtons() {
  const t = useMessages(RUN);
  const variable = useVariable();
  const save = useMutation({ mutationFn: () => downloadViewFile(variable) });
  const open = useOpenViewFile();
  const picker = useRef<HTMLInputElement>(null);
  return (
    <>
      <div className="grid grid-cols-2 gap-2">
        <Button
          variant="outline"
          title={t.saveViewHint(VIEW_FILE_SUFFIX)}
          disabled={save.isPending}
          onClick={() => save.mutate()}
        >
          <Download className="size-3.5" />
          {t.saveView}
        </Button>
        <Button
          variant="outline"
          title={t.openViewHint(VIEW_FILE_SUFFIX)}
          disabled={open.isPending}
          onClick={() => picker.current!.click()}
        >
          <FolderOpen className="size-3.5" />
          {t.openView}
        </Button>
        <input
          ref={picker}
          type="file"
          accept={VIEW_FILE_SUFFIX}
          className="hidden"
          onChange={({ target }) => {
            void target.files?.[0]?.text().then((content) => open.mutate(content));
            // 같은 파일을 다시 골라도 change 이벤트가 오도록 비웁니다.
            target.value = "";
          }}
        />
      </div>
      {save.error && <StatusBox status={{ level: "error", title: t.viewSaveFailed, detail: save.error.message }} />}
      {save.data && <StatusBox status={{ level: "warning", title: t.viewSaved, detail: save.data }} />}
    </>
  );
}
