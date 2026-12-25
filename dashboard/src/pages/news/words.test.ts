import { describe, expect, it } from "vitest";
import type { SwarmNote } from "../../api/types";
import { swarmWords } from "./words";

const note = (patch: Partial<SwarmNote>): SwarmNote => ({ state: "none", reason: "", priority: null, at: null, watch_boosted: false, same_story_as: null, ...patch });

describe("swarmWords", () => {
  it("puts the queue's reason on the 0 to 100 scale the page uses", () => {
    expect(swarmWords(note({ state: "not_queued", reason: "importance 0.15 is below the swarm bar 0.60" }))).toBe("not researched: importance 15 is below the 60 that research needs");
  });

  it("keeps a reason it does not know", () => {
    expect(swarmWords(note({ state: "skipped", reason: "same story as an open one" }))).toBe("skipped: same story as an open one");
  });

  it("says when a watch list hit moved it up", () => {
    expect(swarmWords(note({ state: "queued", reason: "waiting for a research slot (highest priority first)", watch_boosted: true }))).toBe("waiting for research, moved up by a watch list hit");
  });
});
