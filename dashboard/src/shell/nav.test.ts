import { describe, expect, it } from "vitest";
import type { Me } from "../api/types";
import { chatEnabled, destinationsFor } from "./nav";

const user = { id: "u1", email: "a@example.test", display_name: "A", role: "family", is_active: true };

function me(patch: Partial<Me>): Me {
  return {
    user,
    is_admin: false,
    plan: "family",
    sections: [],
    report_kinds: [],
    capabilities: {},
    hide_amounts: false,
    viewing_as: null,
    base_currency: "USD",
    execution_mode: "paper",
    memory: false,
    ...patch,
  };
}

const ids = (viewer: Me) => destinationsFor(viewer).map((destination) => destination.id);

describe("destinationsFor", () => {
  it("shows a family member only what their sections unlock", () => {
    expect(ids(me({ sections: ["performance"] }))).toEqual(["desk", "strategies", "settings"]);
    expect(ids(me({ sections: ["portfolio", "reports"] }))).toEqual(["portfolio", "reports", "settings"]);
  });

  it("unlocks Intelligence with any one of themes, calls or news", () => {
    for (const section of ["themes", "calls", "news"]) {
      expect(ids(me({ sections: [section] }))).toContain("intelligence");
    }
    expect(ids(me({ sections: ["positions"] }))).not.toContain("intelligence");
  });

  it("keeps Review and Operations for an admin", () => {
    const admin = me({ is_admin: true, sections: ["performance", "portfolio", "themes", "reports"] });
    expect(ids(admin)).toEqual(["desk", "strategies", "portfolio", "manual", "intelligence", "reports", "review", "operations", "settings"]);
    expect(ids(me({ sections: ["performance", "portfolio", "themes", "reports"] }))).not.toContain("review");
    expect(ids(me({ sections: ["performance", "portfolio"] }))).not.toContain("manual");
  });

  it("leaves only Settings when nothing is granted", () => {
    expect(ids(me({}))).toEqual(["settings"]);
  });
});

describe("chatEnabled", () => {
  it("follows the plan's chat capability", () => {
    expect(chatEnabled(me({}))).toBe(false);
    expect(chatEnabled(me({ capabilities: { chat: { enabled: false, limits: {} } } }))).toBe(false);
    expect(chatEnabled(me({ capabilities: { chat: { enabled: true, limits: {} } } }))).toBe(true);
  });
});
