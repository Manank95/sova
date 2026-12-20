import { queryOptions } from "@tanstack/react-query";
import { getJson, v1 } from "./client";
import { keys } from "./queries";
import type { ReviewRunsOut, SkillsOut, SkillVersionDetail, SkillVersionsOut } from "./types";

// Reads of the self-improvement loop (M5), admin only. Every key starts with "review", so the
// `review` activity topic and every owner action refetch them. Not in the first load: only
// the Review screens import this file.
const MINUTE = 60_000;
const enc = encodeURIComponent;

/** Every skill: the version in force, what is staged, the trial of an owner's choice. */
export const skillsQuery = queryOptions({
  queryKey: keys.skills,
  queryFn: ({ signal }) => getJson<SkillsOut>(v1("/skills"), signal),
  staleTime: MINUTE,
});

export const skillVersionsQuery = (key: string) =>
  queryOptions({
    queryKey: [...keys.skills, "versions", key],
    queryFn: ({ signal }) => getJson<SkillVersionsOut>(v1(`/skills/${enc(key)}/versions`), signal),
    staleTime: MINUTE,
  });

/** One version: its text, the diff against the version in force, evaluation and trial. */
export const skillVersionQuery = (id: string) =>
  queryOptions({
    queryKey: [...keys.skills, "version", id],
    queryFn: ({ signal }) => getJson<SkillVersionDetail>(v1(`/skill-versions/${enc(id)}`), signal),
    staleTime: MINUTE,
  });

/** The weekly review's runs, newest first, with the schedule. */
export const reviewRunsQuery = queryOptions({
  queryKey: ["review", "runs"],
  queryFn: ({ signal }) => getJson<ReviewRunsOut>(v1("/review/runs?limit=20"), signal),
  staleTime: MINUTE,
});
