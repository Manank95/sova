import { useNavigate } from "@tanstack/react-router";
import { lazy, Suspense, useMemo } from "react";
import { useTheme } from "../theme/ThemeProvider";
import type { PaletteGroup, PaletteItem } from "../ui/CommandPalette";
import { useMe } from "./MeContext";
import { destinationsFor } from "./nav";
import { useViewAs } from "./UserMenu";

const CommandPalette = lazy(() => import("../ui/CommandPalette"));

interface PaletteProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Pages the viewer may open, and the few actions that exist in M0. Search over data is M1. */
export function Palette({ open, onOpenChange }: PaletteProps) {
  const me = useMe();
  const navigate = useNavigate();
  const viewAs = useViewAs();
  const { theme, setTheme } = useTheme();
  const destinations = useMemo(() => destinationsFor(me), [me]);
  const nextMode = theme.mode === "night" ? "day" : "night";

  const groups = useMemo<PaletteGroup[]>(() => {
    const actions: PaletteItem[] = [
      {
        value: "action:mode",
        label: `Switch to ${nextMode}`,
        keywords: ["theme", "dark", "light", "night", "day"],
        icon: nextMode === "day" ? "sun" : "moon",
      },
    ];
    if (me.viewing_as) actions.push({ value: "action:exit-preview", label: "Exit preview", keywords: ["view as"], icon: "eye" });
    return [
      {
        label: "Pages",
        items: destinations.map((destination) => ({
          value: `page:${destination.id}`,
          label: destination.id === "settings" ? "Display settings" : destination.label,
          icon: destination.icon,
        })),
      },
      { label: "Actions", items: actions },
    ];
  }, [destinations, me.viewing_as, nextMode]);

  const run = (value: string) => {
    if (value === "action:mode") setTheme({ mode: nextMode });
    else if (value === "action:exit-preview") viewAs(null);
    else {
      const target = destinations.find((destination) => `page:${destination.id}` === value);
      if (target) void navigate({ to: target.to });
    }
  };

  if (!open) return null;
  return (
    <Suspense fallback={null}>
      <CommandPalette open={open} onOpenChange={onOpenChange} groups={groups} onAction={run} />
    </Suspense>
  );
}
