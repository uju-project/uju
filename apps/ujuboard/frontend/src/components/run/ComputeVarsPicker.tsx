import { X } from "lucide-react";
import { useMessages } from "@uju/board-ui";
import { Combobox } from "@/components/ui/combobox";
import { useVariables } from "@/hooks/queries";
import { RUN } from "./messages";

/**
 * 「계산」이 계산할 변수를 고릅니다. 이 변수가 의존하는 변수도 함께 계산합니다.
 *
 * 처음에는 `uju.toml` 의 기록 변수가 들어 있습니다. 여기에 없는 변수도 화면에서 고르면 그때 계산합니다.
 */
export function ComputeVarsPicker({ names, onChange }: { names: string[]; onChange: (names: string[]) => void }) {
  const t = useMessages(RUN);
  const { data: variables = [] } = useVariables();
  const chosen = new Set(names);
  const options = variables.filter(({ name }) => !chosen.has(name)).map(({ name }) => ({ value: name, name }));
  return (
    <div className="space-y-1.5">
      {names.length > 0 && (
        <ul className="flex flex-wrap gap-1">
          {names.map((name) => (
            <li key={name} className="flex h-6 max-w-full items-center gap-0.5 rounded-sm bg-tray pl-2 pr-0.5 text-xs">
              <span className="truncate">{name}</span>
              <button
                type="button"
                aria-label={t.remove(name)}
                className="rounded-sm p-1 text-ink-muted hover:bg-tray hover:text-ink"
                onClick={() => onChange(names.filter((other) => other !== name))}
              >
                <X className="size-3" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <Combobox
        value={null}
        options={options}
        placeholder={t.addVariable}
        onChange={(name) => onChange([...names, name])}
      />
      {names.length === 0 && <p className="text-xs text-ink-muted">{t.pickComputeVars}</p>}
    </div>
  );
}
