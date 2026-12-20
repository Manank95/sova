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
