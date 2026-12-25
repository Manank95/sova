import type { ReactElement } from "react";
import { useNavigate } from "@tanstack/react-router";
import { MODES, PALETTES, type Theme } from "../theme/sets";
import { useTheme } from "../theme/ThemeProvider";
import { Icon, Menu, MenuItem, MenuNote, MenuSeparator, PaletteSwatch } from "../ui";
import { useMe } from "./MeContext";
import { displayLockReason } from "./useDisplaySync";

/** Mode and palette, one press away from every page. The rest is on Settings, Display. */
export function AppearanceMenu({ trigger, side, align }: { trigger: ReactElement; side?: "bottom" | "right" | "top"; align?: "start" | "end" }) {
  const me = useMe();
  const navigate = useNavigate();
  const { theme, setTheme } = useTheme();
  const locked = displayLockReason(me);
  const pick = (patch: Partial<Theme>) => setTheme(patch);
  return (
    <Menu trigger={trigger} side={side} align={align}>
      {locked && <MenuNote><span className="block max-w-64">{locked}</span></MenuNote>}
      <MenuNote>Mode</MenuNote>
      {MODES.map((mode) => (
        <MenuItem key={mode.value} disabled={locked !== null} onSelect={() => pick({ mode: mode.value })}>
          <Icon name={mode.value === "night" ? "moon" : "sun"} className="text-muted" />
          <span className="flex-1">{mode.label}</span>
          {theme.mode === mode.value && <Icon name="check" size={14} />}
        </MenuItem>
      ))}
      <MenuSeparator />
      <MenuNote>Colours</MenuNote>
      {PALETTES.map((palette) => (
        <MenuItem key={palette.value} disabled={locked !== null} onSelect={() => pick({ palette: palette.value })}>
          <PaletteSwatch palette={palette.value} mode={theme.mode} />
          <span className="flex-1">{palette.label}</span>
          {theme.palette === palette.value && <Icon name="check" size={14} />}
        </MenuItem>
      ))}
      <MenuSeparator />
      <MenuItem onSelect={() => void navigate({ to: "/settings/display" })}>
        <Icon name="sliders" className="text-muted" />
        All display settings
      </MenuItem>
    </Menu>
  );
}
