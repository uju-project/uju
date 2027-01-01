import { type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { APP } from "@/lib/messages";
import { searchItems } from "@/lib/search";
import { fieldClass } from "./input";
import { Highlighted, useOptions } from "./options";

export interface ComboOption {
  value: string;
  /** 목록에 적고 검색하는 이름입니다. */
  name: string;
  /** 이름 오른쪽에 두는 표시입니다. */
  badges?: ReactNode;
}

const MAX_RESULTS = 300;

/** 검색해서 하나를 고르는 칸입니다. */
export function Combobox({
  value,
  onChange,
  options,
  placeholder,
  className,
}: {
  value: string | null;
  onChange: (value: string) => void;
  options: ComboOption[];
  placeholder?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const selected = options.find((option) => option.value === value);
  const close = () => {
    setOpen(false);
    button.current!.focus();
  };

  useEffect(() => {
    if (!open) return;
    const onMouseDown = (event: MouseEvent) => {
      if (!ref.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onMouseDown);
    return () => document.removeEventListener("mousedown", onMouseDown);
  }, [open]);

  return (
    <div ref={ref} className={cn("relative", className)}>
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        title={selected?.value}
        className={cn(fieldClass, "justify-between gap-1.5")}
        onClick={() => setOpen(!open)}
      >
        <span className={cn("truncate", !selected && "text-muted-foreground")}>{selected?.name ?? placeholder}</span>
        <span className="ml-auto flex shrink-0 items-center gap-1">
          {selected?.badges}
          <ChevronDown className="size-4 opacity-60" />
        </span>
      </button>
      {open && (
        <OptionList
          value={value}
          options={options}
          onChoose={(chosen) => {
            onChange(chosen);
            close();
          }}
          onClose={close}
        />
      )}
    </div>
  );
}

/** 펼친 목록입니다. 위의 검색창이 포커스를 받습니다. */
function OptionList({
  value,
  options,
  onChoose,
  onClose,
}: {
  value: string | null;
  options: ComboOption[];
  onChoose: (value: string) => void;
  onClose: () => void;
}) {
  const t = useMessages(APP);
  const [query, setQuery] = useState("");
  const hits = useMemo(() => searchItems(options, query, MAX_RESULTS), [options, query]);
  const { active, activeRef, setActive, onKeyDown } = useOptions({
    count: hits.length,
    onChoose: (index) => onChoose(hits[index].item.value),
    onClose,
  });
  return (
    <div className="absolute z-50 mt-1 w-full overflow-hidden rounded-lg bg-popover shadow-float">
      <input
        autoFocus
        value={query}
        placeholder={t.search}
        aria-label={t.search}
        className={cn(
          "h-8 w-full border-b border-border bg-transparent px-2.5 text-ui outline-none",
          "placeholder:text-muted-foreground",
        )}
        onChange={(event) => {
          setQuery(event.target.value);
          setActive(0);
        }}
        onKeyDown={onKeyDown}
      />
      <div role="listbox" className="max-h-[28rem] overflow-y-auto p-1">
        {hits.length === 0 && <div className="px-2 py-3 text-center text-muted-foreground">{t.noResults}</div>}
        {hits.map(({ item, name }, index) => (
          <div
            key={item.value}
            ref={index === active ? activeRef : undefined}
            role="option"
            aria-selected={item.value === value}
            title={item.value}
            className={cn(
              "flex cursor-pointer items-center gap-1.5 rounded-md px-2 py-1.5",
              index === active && "bg-accent",
              item.value === value && "font-semibold text-primary",
            )}
            onMouseEnter={() => setActive(index)}
            onClick={() => onChoose(item.value)}
          >
            <span className="min-w-0 flex-1 truncate">
              <Highlighted text={item.name} positions={name} />
            </span>
            {item.badges}
          </div>
        ))}
      </div>
    </div>
  );
}
