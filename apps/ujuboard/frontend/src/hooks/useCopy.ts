import { useMutation } from "@tanstack/react-query";
import { copyText } from "@/lib/clipboard";

/** 복사한 결과를 보이는 시간(ms)입니다. */
const RESULT_MS = 1500;

/** `text` 가 반환한 글을 클립보드에 복사합니다. 결과는 잠깐 보인 뒤 `idle` 로 돌아갑니다. */
export function useCopy(text: () => string | Promise<string>) {
  const { mutate, reset, status } = useMutation({
    mutationFn: async () => copyText(await text()),
    onSettled: () => void setTimeout(reset, RESULT_MS),
  });
  return { copy: () => mutate(), status };
}
