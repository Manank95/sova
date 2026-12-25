import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { themeQuery, themesQuery } from "../../api/intel";
import { IconButton, Untrusted } from "../../ui";
import { DebouncedField } from "./DebouncedField";

const MIN_CHARS = 2;
const SHOWN = 6;

interface ThemePickerProps {
  /** The chosen theme's id, from the address. */
  value: string | undefined;
  onChange: (id: string | undefined) => void;
}

/**
 * A theme filter that searches as you type (`/themes?status=all&q=`), instead of loading
 * every theme to fill a list. The chosen theme is shown by its title with a way to clear it.
 */
export function ThemePicker({ value, onChange }: ThemePickerProps) {
  const [text, setText] = useState("");
  const chosen = useQuery({ ...themeQuery(value ?? ""), enabled: Boolean(value) });
  const found = useQuery({ ...themesQuery("all", text), enabled: !value && text.length >= MIN_CHARS });
  if (value) {
    return (
      <div className="flex min-w-0 flex-col gap-1">
        <span className="text-data text-muted">Theme</span>
        <span className="flex h-control min-w-0 items-center gap-1 rounded-control border border-line bg-bg pl-control-x text-ui">
          <Untrusted className="min-w-0 flex-1 truncate">{chosen.data?.title ?? "The linked theme"}</Untrusted>
          <IconButton icon="close" label="Clear the theme filter" onClick={() => onChange(undefined)} />
        </span>
      </div>
    );
  }
  const matches = text.length >= MIN_CHARS ? (found.data?.items ?? []).slice(0, SHOWN) : [];
  return (
    <div className="relative min-w-0">
      <DebouncedField label="Theme, search by title" type="search" value={text} onCommit={setText} placeholder="Part of its title" />
      {text.length >= MIN_CHARS && (
        <ul aria-label="Matching themes" className="absolute top-full left-0 z-20 m-0 mt-1 flex w-80 max-w-[90vw] list-none flex-col rounded-control border border-line bg-surface p-1 shadow-overlay">
          {found.isPending && <li className="px-2 py-1 text-data text-muted">Searching</li>}
          {found.isError && <li className="px-2 py-1 text-data text-muted">The theme search did not answer. Try again in a moment.</li>}
          {found.data && matches.length === 0 && <li className="px-2 py-1 text-data text-muted">No theme matches "{text}".</li>}
          {matches.map((theme) => (
            <li key={theme.id}>
              <button
                type="button"
                onClick={() => {
                  setText("");
                  onChange(theme.id);
                }}
                className="flex min-h-8 w-full items-center rounded-cell px-2 py-1 text-left text-ui hover:bg-raised"
              >
                <Untrusted className="[overflow-wrap:anywhere]">{theme.title}</Untrusted>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
