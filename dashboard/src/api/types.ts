// The API contract of /api/v1. Every name here is the backend's Pydantic model of the same name
// (backend/sova/api/v1/schemas.py), taken from the generated OpenAPI types in schema.d.ts:
// `make api-types` (or `pnpm api-types`) regenerates that file, so a renamed backend field
// fails `tsc` here instead of failing on screen.
//
// Timestamps are ISO 8601 strings in UTC; decimals travel as strings. A field with a server
// default is optional in the generated types, so readers supply the same default (`?? []`).
import type { components } from "./schema";

type Schemas = components["schemas"];

/** `amount` is null when the caller may not see amounts; percentages are never hidden. */
export type Money = Schemas["Money"];

export type UserOut = Schemas["UserOut"];
export type Capability = Schemas["Capability"];
export type Me = Schemas["Me"];
export type PlanOut = Schemas["PlanOut"];
export type AccessOut = Schemas["AccessOut"];
export type UserWithAccess = Schemas["UserWithAccess"];
export type UserCreate = Schemas["UserCreate"];
export type AccessPatch = Schemas["AccessPatch"];
export type MutationResult = Schemas["MutationResult"];

export type MarketIndex = Schemas["MarketIndex"];
export type WatchGroup = Schemas["WatchGroup"];
export type WatchRow = Schemas["WatchRow"];
export type MarketSession = Schemas["MarketSession"];
export type Benchmark = Schemas["Benchmark"];
export type DeskSummary = Schemas["DeskSummary"];
export type LastDecision = Schemas["LastDecision"];
export type CallStats = Schemas["CallStats"];
export type StrategyRow = Schemas["StrategyRow"];
export type AttentionItem = Schemas["AttentionItem"];
export type Severity = AttentionItem["severity"];

/** `title` and `detail` may quote a fetched headline: render as text only. */
export type ActivityItem = Schemas["ActivityItem"];
export type ActivityKind = ActivityItem["kind"];
export type ActivityPage = Schemas["ActivityPage"];
export type RunningJob = Schemas["RunningJob"];

export type WorkerHealth = Schemas["WorkerHealth"];
export type LlmBudget = Schemas["LlmBudget"];
export type OpsHealth = Schemas["OpsHealth"];

// ---- fund views (M1). Prices are per unit in the instrument currency and are never hidden;
// quantities, values, P&L and fees are null for a hide-amounts viewer.
export type RiskCheckOut = Schemas["RiskCheckOut"];
export type CurvePoint = Schemas["CurvePoint"];
export type PerformanceStats = Schemas["PerformanceStats"];
export type Performance = Schemas["Performance"];
export type RangeKey = Performance["range"];
export type StrategyAllocation = Schemas["StrategyAllocation"];
export type StrategyEvidence = Schemas["StrategyEvidence"];
export type StrategyControls = Schemas["StrategyControls"];
export type StrategyDetail = Schemas["StrategyDetail"];
export type PositionRow = Schemas["PositionRow"];
export type PositionGroup = Schemas["PositionGroup"];
export type PositionsOut = Schemas["PositionsOut"];
export type PortfolioSummary = Schemas["PortfolioSummary"];
export type ExposureBar = Schemas["ExposureBar"];
export type ExposureOut = Schemas["ExposureOut"];
export type ExposureBy = ExposureOut["by"];
export type OrderRow = Schemas["OrderRow"];
export type OrderPage = Schemas["OrderPage"];
export type FillRow = Schemas["FillRow"];
export type FillPage = Schemas["FillPage"];
export type LotRow = Schemas["LotRow"];
export type LotPage = Schemas["LotPage"];
export type DecisionRow = Schemas["DecisionRow"];
export type DecisionPage = Schemas["DecisionPage"];
/** `claim` is model-written text: render as text only. */
export type PredictionRow = Schemas["PredictionRow"];
export type CalibrationBin = Schemas["CalibrationBin"];
export type StrategyCalls = Schemas["StrategyCalls"];
export type ConfigChange = Schemas["ConfigChange"];
export type StrategyConfig = Schemas["StrategyConfig"];
export type BacktestRow = Schemas["BacktestRow"];
export type StrategySpec = Schemas["StrategySpec"];
export type AllocationRow = Schemas["AllocationRow"];
export type AllocationsOut = Schemas["AllocationsOut"];
export type AllocationChange = Schemas["AllocationChange"];
export type TreemapNode = Schemas["TreemapNode"];
export type InstrumentRef = Schemas["InstrumentRef"];
export type InstrumentDetail = Schemas["InstrumentDetail"];
export type BarsOut = Schemas["BarsOut"];
export type BarInterval = BarsOut["interval"];

/** Titles and claim text come from fetched documents: render as text only. */
export type AuditChain = Schemas["AuditChain"];
export type ChainSignal = Schemas["ChainSignal"];
export type SearchOut = Schemas["SearchOut"];
export type SearchGroup = Schemas["SearchGroup"];
export type SearchHit = Schemas["SearchHit"];
export type SearchKind = SearchGroup["kind"];

export type ReasonBody = Schemas["ReasonBody"];
export type TargetBody = Schemas["TargetBody"];
export type BoundsValues = Schemas["BoundsValues"];
export type BoundsBody = Schemas["BoundsBody"];
export type RiskLimitBody = Schemas["RiskLimitBody"];
export type RiskLimitOut = Schemas["RiskLimitOut"];
export type RiskLimitChange = Schemas["RiskLimitChange"];
export type RiskLimitsOut = Schemas["RiskLimitsOut"];

// ---- intelligence views (M2). Titles, summaries, claims, rationales, watch items and
// headlines are fetched or model-written: render as text only.
export type ThemeRef = Schemas["ThemeRef"];
export type EventRef = Schemas["EventRef"];
export type PairedDiff = Schemas["PairedDiff"];
export type BaselineStat = Schemas["BaselineStat"];
export type FollowedPnl = Schemas["FollowedPnl"];
export type ScoreboardRow = Schemas["ScoreboardRow"];
export type ScoreboardOut = Schemas["ScoreboardOut"];
export type ScoreboardBy = ScoreboardOut["by"];
export type CalibrationOut = Schemas["CalibrationOut"];
export type LedgerRow = Schemas["LedgerRow"];
export type LedgerPage = Schemas["LedgerPage"];
export type PredictionDetail = Schemas["PredictionDetail"];
export type WatchRate = Schemas["WatchRate"];
export type AttentionOut = Schemas["AttentionOut"];
export type ThemeRow = Schemas["ThemeRow"];
export type ThemesOut = Schemas["ThemesOut"];
export type ThemeStatus = ThemesOut["status"];
export type AffectedOut = Schemas["AffectedOut"];
export type HistoryLink = Schemas["HistoryLink"];
export type ThemePosition = Schemas["ThemePosition"];
export type ThemeDetail = Schemas["ThemeDetail"];
export type ThemeEventRow = Schemas["ThemeEventRow"];
export type ThemeEventPage = Schemas["ThemeEventPage"];
export type WatchItemOut = Schemas["WatchItemOut"];
export type ThemeWatchOut = Schemas["ThemeWatchOut"];
export type DuplicateSide = Schemas["DuplicateSide"];
export type ThemeDuplicate = Schemas["ThemeDuplicate"];
export type ThemeDuplicatesOut = Schemas["ThemeDuplicatesOut"];
export type ThemeMergeBody = Schemas["ThemeMergeBody"];
export type SwarmNote = Schemas["SwarmNote"];
export type EventRow = Schemas["EventRow"];
export type EventPage = Schemas["EventPage"];
export type EventDetail = Schemas["EventDetail"];
export type SourceRow = Schemas["SourceRow"];
export type SourcesOut = Schemas["SourcesOut"];
export type ReportEntry = Schemas["ReportEntry"];
export type ReportKind = Schemas["ReportKind"];
export type ReportIndex = Schemas["ReportIndex"];
export type ReportOut = Schemas["ReportOut"];
export type ChainTheme = Schemas["ChainTheme"];
export type MergeCheck = Schemas["MergeCheck"];
export type Facet = Schemas["Facet"];
export type CallFacets = Schemas["CallFacets"];
export type EventFacets = Schemas["EventFacets"];

// ---- chat, proposals and research (M3). An answer is model text that paraphrases fetched
// content; a ref's `label` can be a headline; a proposal's `reason` is model-written: render
// all of them as text only.
export type ChatRef = Schemas["ChatRef"];
export type ChatToolCall = Schemas["ChatToolCall"];
export type ChatMessageOut = Schemas["ChatMessageOut"];
export type ChatPendingLaunch = Schemas["ChatPendingLaunch"];
export type ChatSessionOut = Schemas["ChatSessionOut"];
export type ChatSessionDetail = Schemas["ChatSessionDetail"];
export type ChatContext = Schemas["ChatContext"];
export type ChatContextRef = Schemas["ChatContextRef"];
export type ChatMessageBody = Schemas["ChatMessageBody"];
export type ChatUsage = Schemas["ChatUsage"];
export type ChatToolInfo = Schemas["ChatToolInfo"];
export type ChatTier = ChatToolInfo["tier"];
export type ChatTextEvent = Schemas["ChatTextEvent"];
export type ChatToolCallEvent = Schemas["ChatToolCallEvent"];
export type ChatToolResultEvent = Schemas["ChatToolResultEvent"];
export type ChatCitationEvent = Schemas["ChatCitationEvent"];
export type ChatProposalEvent = Schemas["ChatProposalEvent"];
export type ChatLaunchEvent = Schemas["ChatLaunchEvent"];
export type ChatUsageEvent = Schemas["ChatUsageEvent"];
export type ChatErrorEvent = Schemas["ChatErrorEvent"];
export type ChatDoneEvent = Schemas["ChatDoneEvent"];
export type ProposalOut = Schemas["ProposalOut"];
export type ProposalsOut = Schemas["ProposalsOut"];
export type ResearchRunBody = Schemas["ResearchRunBody"];
export type ResearchRunOut = Schemas["ResearchRunOut"];

// ---- owner memory (M4). A note's `text`, `reason` and evidence labels may be model-written
// (an agent proposed it): render them as text only, isolated where they sit in our sentences.
export type MemoryOut = Schemas["MemoryOut"];
export type MemoriesOut = Schemas["MemoriesOut"];
export type MemoryScope = Schemas["MemoryScope"];
export type MemoryCounts = Schemas["MemoryCounts"];
export type MemoryCreate = Schemas["MemoryCreate"];
export type MemoryEdit = Schemas["MemoryEdit"];
export type MemoryAccept = Schemas["MemoryAccept"];
export type MemoryReason = Schemas["MemoryReason"];
export type MemoryKind = MemoryOut["kind"];
export type MemoryStatus = MemoryOut["status"];
export type ChainOwnerNote = Schemas["ChainOwnerNote"];

// ---- the self-improvement loop (M5). A reviewer draft's text, the reviewer's `model` text and
// a run's `summary` are model-written: render them as text only, isolated in our sentences.
export type SkillVersionRef = Schemas["SkillVersionRef"];
export type SkillStatus = SkillVersionRef["status"];
export type TrialFigures = Schemas["TrialFigures"];
export type SkillRow = Schemas["SkillRow"];
export type SkillsOut = Schemas["SkillsOut"];
export type SkillVersionRow = Schemas["SkillVersionRow"];
export type SkillVersionsOut = Schemas["SkillVersionsOut"];
export type DiffLine = Schemas["DiffLine"];
export type FactBlock = Schemas["FactBlock"];
export type ReviewModelText = Schemas["ReviewModelText"];
export type SkillEvaluation = Schemas["SkillEvaluation"];
export type SkillVersionDetail = Schemas["SkillVersionDetail"];
export type SkillActivateBody = Schemas["SkillActivateBody"];
export type ReviewInbox = Schemas["ReviewInbox"];
export type ReviewRefusal = Schemas["ReviewRefusal"];
export type ReviewRunOut = Schemas["ReviewRunOut"];
export type ReviewRunsOut = Schemas["ReviewRunsOut"];
export type BacktestFigures = Schemas["BacktestFigures"];
export type EvalWindow = Schemas["EvalWindow"];
export type ParamEvaluation = Schemas["ParamEvaluation"];
export type ParamBounds = Schemas["ParamBounds"];
export type ReviewProposalDetail = Schemas["ReviewProposalDetail"];
export type ProposalAccept = Schemas["ProposalAccept"];

// ---- graph and map (M6). Labels and rationales are fetched or model-written text: render
// as text only. `needs_human_review` travels with an event's headline wherever it appears.
export type GraphNode = Schemas["GraphNode"];
export type GraphNodeType = GraphNode["type"];
export type GraphEdge = Schemas["GraphEdge"];
export type GraphRelationOut = Schemas["GraphRelationOut"];
export type GraphNeighborhood = Schemas["GraphNeighborhood"];
export type GraphSearchOut = Schemas["GraphSearchOut"];
export type CountryRef = Schemas["CountryRef"];
export type MapCountryEvents = Schemas["MapCountryEvents"];
export type MapCoverage = Schemas["MapCoverage"];
export type MapEventsOut = Schemas["MapEventsOut"];
export type MapCountryMarket = Schemas["MapCountryMarket"];
export type MapCurrencyMove = Schemas["MapCurrencyMove"];
export type MapMarketsOut = Schemas["MapMarketsOut"];
export type MarketWindow = MapMarketsOut["window"];
export type MapCountryTouch = Schemas["MapCountryTouch"];
export type MapLink = Schemas["MapLink"];
export type MapLinksOut = Schemas["MapLinksOut"];

// ---- settings and operations (M7). A job's `error` and `skipped`, a doctor check's `detail`
// and `hint`, and an audit row's `before` / `after` / `context` can quote fetched or
// model-written text: render them as text only.
export type DisplayPrefs = Schemas["DisplayPrefs"];
export type AccessOptions = Schemas["AccessOptions"];
export type OpsJob = Schemas["OpsJob"];
export type OpsJobRun = Schemas["OpsJobRun"];
export type OpsJobsOut = Schemas["OpsJobsOut"];
export type OpsJobRunsPage = Schemas["OpsJobRunsPage"];
export type DoctorCheck = Schemas["DoctorCheck"];
export type OpsDoctorOut = Schemas["OpsDoctorOut"];
export type OpsCostOut = Schemas["OpsCostOut"];
export type OpsCostRow = Schemas["OpsCostRow"];
export type CostRange = OpsCostOut["range"];
export type CostBy = OpsCostOut["by"];
export type OpsBudgetOut = Schemas["OpsBudgetOut"];
export type OpsDataQualityOut = Schemas["OpsDataQualityOut"];
export type BarGap = Schemas["BarGap"];
export type SplitApplied = Schemas["SplitApplied"];
export type CallCoverageRow = Schemas["CallCoverageRow"];
export type AuditLogRow = Schemas["AuditLogRow"];
export type AuditLogPage = Schemas["AuditLogPage"];

// The owner's manual account.
export type ManualAccount = Schemas["ManualAccountOut"];
export type ManualHolding = Schemas["ManualHolding"];
export type ManualWaiting = Schemas["ManualWaiting"];
export type ManualQuote = Schemas["ManualQuoteOut"];
export type ManualTrade = Schemas["ManualTrade"];
export type ManualTradePage = Schemas["ManualTradePage"];
export type ManualValuePoint = Schemas["ManualValuePoint"];
export type ManualOpenBody = Schemas["ManualOpenBody"];
export type ManualOrderBody = Schemas["ManualOrderBody"];
export type ManualCancelBody = Schemas["ManualCancelBody"];
