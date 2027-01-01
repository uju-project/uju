import type { Variable } from "@/api/types";
import { useMessages } from "@uju/board-ui/i18n";
import { Combobox, type ComboOption } from "@/components/ui/combobox";
import { PanelActions } from "@/components/PanelActions";
import { VariableKindIcon } from "@/components/VariableKindIcon";
import { useFields, useVariableMap } from "@/hooks/queries";
import { APP } from "@/lib/messages";
import { useBoardStore, useVariable } from "@/store/useBoardStore";
import { CopyTableButton } from "./CopyTableButton";
import { Badge, TypeBadges } from "./TypeBadges";
import { ValueView } from "./ValueView";

/** 오른쪽 패널입니다. 고른 변수의 계산한 값을 차트와 표로 보입니다. */
export function DataPanel() {
  const variable = useVariableMap().get(useVariable() ?? "");
  return (
    <section className="flex h-full min-h-0 flex-col bg-card">
      <div className="ide-panel-header gap-1 pl-3 pr-1">
        {variable && (
          <>
            <VariableKindIcon variable={variable} />
            <span className="ml-1 truncate font-semibold" title={variable.name}>
              {variable.name}
            </span>
            <VariableBadges variable={variable} />
          </>
        )}
        <div className="ml-auto flex shrink-0">
          <CopyTableButton />
          <PanelActions panel="right" />
        </div>
      </div>
      {variable?.data_kind === "record" && <FieldPicker record={variable.name} />}
      <div className="min-h-0 flex-1">
        <ValueView />
      </div>
    </section>
  );
}

/** 변수가 반환하는 값의 타입입니다. Record 는 스칼라 필드와 배열 필드의 수를 적습니다. */
function VariableBadges({ variable }: { variable: Variable }) {
  const t = useMessages(APP);
  const { scalar_fields: scalars, array_fields: arrays } = variable;
  return (
    <>
      <TypeBadges dtype={variable.dtype} shape={variable.shape} />
      {scalars > 0 && <Badge tone="green">{t.scalarCount(scalars)}</Badge>}
      {arrays > 0 && <Badge tone="amber">{t.arrayCount(arrays)}</Badge>}
    </>
  );
}

/** 선택 상자에서 스칼라 필드들을 함께 보는 항목의 값입니다. 필드 이름에는 빈칸이 없습니다. */
const SCALARS = "scalar fields";

/**
 * 볼 필드를 고릅니다. 스칼라 필드들은 한 표에 함께 보이고, 배열 필드는 하나씩 봅니다. 배열 필드가 없으면 고를 것이
 * 없습니다.
 */
function FieldPicker({ record }: { record: string }) {
  const t = useMessages(APP);
  const { data: fields = [] } = useFields(record);
  const field = useBoardStore((state) => state.field);
  const setField = useBoardStore((state) => state.setField);

  const arrays = fields.filter((item) => item.data_kind !== "scalar");
  if (arrays.length === 0) return null;
  const options: ComboOption[] = arrays.map(({ name, dtype, shape }) => ({
    value: name,
    name,
    badges: <TypeBadges dtype={dtype} shape={shape} />,
  }));
  if (arrays.length < fields.length) options.unshift({ value: SCALARS, name: t.scalarFields });
  return (
    <div className="flex shrink-0 items-center gap-2 px-3 pb-1 pt-2.5">
      <span className="shrink-0 text-meta text-muted-foreground">{t.field}</span>
      <Combobox
        className="w-64"
        // 고르지 않으면 서버가 스칼라 필드들을 보이고, 스칼라 필드가 없으면 첫 필드를 보입니다.
        value={field ?? options[0].value}
        options={options}
        onChange={(value) => setField(value === SCALARS ? null : value)}
      />
    </div>
  );
}
