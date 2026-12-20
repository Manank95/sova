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
