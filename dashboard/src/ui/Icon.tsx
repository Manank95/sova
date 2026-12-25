import {
  ArrowDown, ArrowUp, ArrowUpRight, Bell, Bot, BookOpen, Briefcase, Calendar, CandlestickChart, Check, ChevronDown, ChevronLeft,
  ChevronRight, ChevronsUpDown, CircleAlert, CircleHelp, CirclePause, Clock, Coins, Crosshair, Ellipsis, Expand, ExternalLink, Eye, FileText,
  Filter, Flag, Flame, Gauge, Globe, History, Inbox, Info, LayoutDashboard, Link2, List, Lock, LocateFixed, LogOut, MessageSquare, Minus, Moon, Newspaper,
  OctagonX, Palette, PanelLeftClose, PanelLeftOpen, Pause, Play, Plus, Printer, Radar, RotateCcw, Scale, Search, Send, Settings, ShieldCheck,
  SlidersHorizontal, Sparkles, Sun, Table2, Target, TrendingUp, TriangleAlert, User, Users, Waypoints, Workflow, X, Zap,
  type LucideIcon,
} from "lucide-react";

// The product's names for its icons. Lucide is one drawn family (24 px grid, one stroke), so
// every glyph on a screen has the same weight; components ask for a meaning, not a drawing.
const ICONS = {
  desk: LayoutDashboard,
  strategies: Workflow,
  portfolio: Briefcase,
  intelligence: Radar,
  calls: Target,
  themes: Flame,
  news: Newspaper,
  graph: Waypoints,
  map: Globe,
  reports: FileText,
  review: Inbox,
  operations: Gauge,
  settings: Settings,
  chat: MessageSquare,
  search: Search,
  flag: Flag,
  bell: Bell,
  moon: Moon,
  sun: Sun,
  close: X,
  chevronDown: ChevronDown,
  chevronRight: ChevronRight,
  chevronLeft: ChevronLeft,
  upDown: ChevronsUpDown,
  more: Ellipsis,
  info: Info,
  help: CircleHelp,
  warn: TriangleAlert,
  alert: CircleAlert,
  fault: OctagonX,
  sortUp: ArrowUp,
  sortDown: ArrowDown,
  arrowUpRight: ArrowUpRight,
  external: ExternalLink,
  check: Check,
  clock: Clock,
  history: History,
  calendar: Calendar,
  lock: Lock,
  pause: Pause,
  paused: CirclePause,
  play: Play,
  eye: Eye,
  plus: Plus,
  minus: Minus,
  reset: RotateCcw,
  locate: LocateFixed,
  expand: Expand,
  filter: Filter,
  sliders: SlidersHorizontal,
  palette: Palette,
  user: User,
  users: Users,
  logout: LogOut,
  railClose: PanelLeftClose,
  railOpen: PanelLeftOpen,
  print: Printer,
  send: Send,
  link: Link2,
  list: List,
  table: Table2,
  trend: TrendingUp,
  candles: CandlestickChart,
  coins: Coins,
  scale: Scale,
  shield: ShieldCheck,
  bot: Bot,
  zap: Zap,
  spark: Sparkles,
  book: BookOpen,
  target: Crosshair,
} as const satisfies Record<string, LucideIcon>;

export type IconName = keyof typeof ICONS;

interface IconProps {
  name: IconName;
  size?: number;
  className?: string;
}

/** Decorative by default: the control or the text beside it carries the name. */
export function Icon({ name, size = 16, className }: IconProps) {
  const Glyph = ICONS[name];
  // 1.5 px on screen at every size, so a 14 px icon is not thinner than a 20 px one.
  return <Glyph size={size} strokeWidth={1.5} absoluteStrokeWidth aria-hidden="true" className={className ? `shrink-0 ${className}` : "shrink-0"} />;
}
