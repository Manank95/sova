// The kit. Pages and the shell import only from here; Radix and UI SDK are imported only by
// files in this folder, so swapping a behaviour library is a contained change (plan §3).
// Not re-exported on purpose, to keep them out of the first load: `ui/Prose` (the report
// serif), `ui/CommandPalette` (opened on demand), `ui/lazy` (the time-series chart and the
// Markdown viewer, each its own chunk) and `ui/Treemap` (d3-hierarchy, portfolio only).
export { AllocationBar } from "./AllocationBar";
export { Accuracy, accuracyOf, accuracyWords, BETTER, COIN_FLIP, countOf, FEW } from "./Accuracy";
export { AllocationMeter } from "./AllocationMeter";
export { Badge, Count, StatusDot, type DotShape, type Tone } from "./Badge";
export { Button, IconButton } from "./Button";
export { BarList, catColour, Donut, Legend, StackedBar, type BarItem, type Part } from "./Bars";
export { CapBar } from "./CapBar";
export { Checkbox } from "./Checkbox";
export { cx } from "./cx";
export { DataTable, type Column } from "./DataTable";
export { ConfirmDialog, Dialog, Drawer, focusAfterDialog, focusPage, GuardedDialog } from "./Dialog";
export { DateField } from "./DateField";
export { Disclosure } from "./Disclosure";
export { CONTROL, RangeField, Segmented, SelectField, TextField } from "./Field";
export { GroupedTable, type TableGroup } from "./GroupedTable";
export { GLOSSARY, type GlossaryKey } from "./glossary";
export { Help } from "./Help";
export { Icon, type IconName } from "./Icon";
export { InjectionFlag } from "./InjectionFlag";
export { KeyValueTree } from "./KeyValueTree";
export { Menu, MenuItem, MenuNote, MenuSeparator, MenuSub } from "./Menu";
export { MoneyText } from "./MoneyText";
export { Rolling, useLeaving } from "./motion";
export { OptionCards } from "./OptionCards";
export { Breadcrumbs, PageHeader, type Crumb } from "./PageHeader";
export { Panel } from "./Panel";
export { Pct } from "./Pct";
export { RangeBar } from "./RangeBar";
export { ReliabilityDiagram, type ReliabilityBin } from "./ReliabilityDiagram";
export { Sparkline } from "./Sparkline";
export { Stat } from "./Stat";
export { EmptyState, ErrorState, Skeleton, SkeletonRows } from "./states";
export { Switch } from "./Switch";
export { TabPanel, Tabs } from "./Tabs";
export { ToastProvider, useToast, type ToastAction } from "./Toast";
export { isolate, Untrusted } from "./Untrusted";
export { Tooltip, TooltipProvider } from "./Tooltip";
export { Term } from "./Term";
export { StatTile, TileRow } from "./Tile";
export { PaletteSwatch } from "./PaletteSwatch";
