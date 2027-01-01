import { useMessages } from "@uju/board-ui/i18n";
import { Combobox } from "@/components/ui/combobox";
import { usePolicyFiles } from "@/hooks/queries";
import { useDebounced } from "@/hooks/useDebounced";
import { RUN } from "./messages";

/** 폴더 이름을 입력하는 동안 기다렸다가 목록을 읽는 시간(ms)입니다. */
const TYPING_MS = 400;

const baseName = (path: string) => path.split(/[\\/]/).pop()!;

/** 계약 폴더의 파일 가운데 하나를 고릅니다. 브라우저는 PC 의 폴더를 읽지 못하므로 서버가 목록을 보냅니다. */
export function PolicyFilePicker({
  folder,
  value,
  onChange,
}: {
  folder: string;
  value: string | null;
  onChange: (path: string) => void;
}) {
  const t = useMessages(RUN);
  const typed = useDebounced(folder.trim(), TYPING_MS);
  const { data, isError, isFetching } = usePolicyFiles(typed);

  const options = (data?.files ?? []).map(({ name, path }) => ({ value: path, name }));
  // 다른 폴더의 파일을 골랐으면 그 파일도 목록에 둡니다.
  if (value && !options.some((option) => option.value === value)) {
    options.unshift({ value, name: baseName(value) });
  }
  const noFiles = data?.files.length === 0 && t.noPolicyFiles;
  const hint = !typed ? t.policyDirHint : isError ? t.policyDirMissing : noFiles;
  return (
    <>
      <Combobox
        value={value}
        options={options}
        placeholder={isFetching ? t.listing : t.pickPolicyFile}
        onChange={onChange}
      />
      {hint && <p className="mt-1 text-meta text-muted-foreground">{hint}</p>}
    </>
  );
}
