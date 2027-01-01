import { ArrowLeft, ArrowRight } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { APP } from "@/lib/messages";
import { useBoardStore } from "@/store/useBoardStore";
import { IconButton } from "./ui/icon-button";

/** 변수를 고른 기록에서 뒤와 앞으로 가는 버튼입니다. */
export function HistoryButtons({ size }: { size?: "sm" | "lg" }) {
  const t = useMessages(APP);
  const { entries, index } = useBoardStore((state) => state.history);
  const step = useBoardStore((state) => state.step);
  return (
    <>
      <IconButton size={size} label={t.back} disabled={index <= 0} onClick={() => step(-1)}>
        <ArrowLeft />
      </IconButton>
      <IconButton size={size} label={t.forward} disabled={index + 1 >= entries.length} onClick={() => step(1)}>
        <ArrowRight />
      </IconButton>
    </>
  );
}
