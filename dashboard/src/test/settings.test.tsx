import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { setViewAs } from "../api/client";
import type { AccessOptions, DisplayPrefs, Me, UserWithAccess } from "../api/types";
import { DISPLAY_UNSAVED_KEY } from "../shell/useDisplaySync";
import { accessWords } from "../shell/ViewAsBanner";
import { DEFAULT_THEME } from "../theme/sets";
import { THEME_STORAGE_KEY } from "../theme/theme";
import { FAMILY, guest, OWNER, renderAt, stubApi, type Sent } from "./harness";

// Settings (M7): the Display choice against the server's copy, the Access note and its
// read-only listing, the preview banner. Canned answers; nothing is saved anywhere real.

const root = () => document.documentElement;
const stored = (): Record<string, string> => JSON.parse(localStorage.getItem(THEME_STORAGE_KEY) ?? "{}");
const puts = (sent: Sent[]) => sent.filter((request) => request.method === "PUT" && request.path === "/api/v1/me/display");
const SERVER: DisplayPrefs = { mode: "day", palette: "sova", font: "system", radius: "soft", density: "tight", ticker: "off" };
/** Answers the save with what was sent, as the API does. */
const echo = (sent: Sent) => sent.body;

describe("Display: the server's copy and the browser's cache", () => {
  it("replaces what localStorage painted with Me.display once /me has answered, and sends nothing", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify({ ...DEFAULT_THEME, palette: "once" }));
    const sent = stubApi({ ...OWNER, display: SERVER }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    await waitFor(() => expect(root().getAttribute("data-palette")).toBe("sova"));
    expect(root().getAttribute("data-mode")).toBe("day");
    expect(root().getAttribute("data-density")).toBe("tight");
    // The cache now holds the server's choice, so the next load paints it before /me arrives.
    expect(stored()).toEqual(SERVER);
    expect(within(screen.getByRole("group", { name: "Palette" })).getByRole<HTMLInputElement>("radio", { name: /^Sova/ }).checked).toBe(true);
    expect(puts(sent)).toHaveLength(0);
  });

  it("keeps the browser's choice for a person with nothing saved, and writes nothing for them", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify({ ...DEFAULT_THEME, palette: "once" }));
    const sent = stubApi({ ...OWNER, display: null }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    expect(root().getAttribute("data-palette")).toBe("once");
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(puts(sent)).toHaveLength(0);
  });

  it("saves a choice with PUT /me/display (all six values), once for a quick run of choices", async () => {
    const sent = stubApi({ ...OWNER, display: SERVER }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await waitFor(() => expect(root().getAttribute("data-palette")).toBe("sova"));
    fireEvent.click(await screen.findByRole("radio", { name: /^Once/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^Night/ }));
    // Applied at once and cached, before the save is sent.
    expect(root().getAttribute("data-palette")).toBe("once");
    expect(stored().mode).toBe("night");
    expect(puts(sent)).toHaveLength(0);
    await waitFor(() => expect(puts(sent)).toHaveLength(1));
    expect(puts(sent)[0]!.body).toEqual({ ...SERVER, palette: "once", mode: "night" });
    expect(puts(sent)[0]!.headers["X-Sova-View-As"]).toBeUndefined();
    // The answer does not undo the choice, and no second save follows it.
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(root().getAttribute("data-palette")).toBe("once");
    expect(puts(sent)).toHaveLength(1);
  });

  it("says when the server did not save, and keeps the choice in this browser", async () => {
    const sent = stubApi({ ...OWNER, display: null }, { "/api/v1/me/display": { status: 500, detail: "database is down" } });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    fireEvent.click(screen.getByRole("radio", { name: /^Day/ }));
    expect(await screen.findByText(/kept in this browser only for now: the server did not save it \(database is down\)\. It is sent again with your next change, or the next time Sova loads in this browser\./)).toBeTruthy();
    expect(puts(sent)).toHaveLength(1);
    expect(root().getAttribute("data-mode")).toBe("day");
    expect(stored().mode).toBe("day");
    // The choice is marked as not yet on the server, for the next load.
    expect(localStorage.getItem(DISPLAY_UNSAVED_KEY)).toBe(OWNER.user.id);
  });

  it("sends an unsaved choice again on the next load instead of letting the server's older look replace it", async () => {
    // The last visit chose Once; the save failed; the server still holds its older look.
    localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify({ ...SERVER, palette: "once" }));
    localStorage.setItem(DISPLAY_UNSAVED_KEY, OWNER.user.id);
    const sent = stubApi({ ...OWNER, display: SERVER }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    await waitFor(() => expect(puts(sent)).toHaveLength(1));
    expect(puts(sent)[0]!.body).toEqual({ ...SERVER, palette: "once" });
    await waitFor(() => expect(localStorage.getItem(DISPLAY_UNSAVED_KEY)).toBeNull());
    expect(root().getAttribute("data-palette")).toBe("once");
    expect(stored().palette).toBe("once");
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(puts(sent)).toHaveLength(1);
  });

  it("does not retry another person's unsaved choice: the server's look for this person wins", async () => {
    localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify({ ...SERVER, palette: "once" }));
    localStorage.setItem(DISPLAY_UNSAVED_KEY, "someone-else");
    const sent = stubApi({ ...OWNER, display: SERVER }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await waitFor(() => expect(root().getAttribute("data-palette")).toBe("sova"));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(puts(sent)).toHaveLength(0);
  });

  it("drops a /me answer that was fetched before a save and lands after it", async () => {
    // /me is slow the second time: it is asked for before the save and answers after it,
    // still carrying the look from before the save.
    let meReads = 0;
    let release!: () => void;
    const held = new Promise<void>((resolve) => (release = resolve));
    const slowMe = async (request: Sent) => {
      meReads += 1;
      if (meReads > 1) {
        await new Promise<void>((resolve, reject) => {
          request.signal?.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")));
          void held.then(resolve);
        });
      }
      return { ...OWNER, display: SERVER };
    };
    const sent = stubApi(OWNER, { "/api/v1/me": slowMe, "/api/v1/me/display": echo });
    const { queryClient } = renderAt("/settings/display");
    await waitFor(() => expect(root().getAttribute("data-palette")).toBe("sova"));
    const stale = queryClient.refetchQueries({ queryKey: ["me"] }).catch(() => undefined);
    await waitFor(() => expect(meReads).toBe(2));
    fireEvent.click(await screen.findByRole("radio", { name: /^Once/ }));
    await waitFor(() => expect(puts(sent)).toHaveLength(1));
    await waitFor(() => expect(localStorage.getItem(DISPLAY_UNSAVED_KEY)).toBeNull());
    release();
    await stale;
    await new Promise((resolve) => setTimeout(resolve, 100));
    // The newer choice stands on screen, in the cache and in what the app holds of /me.
    expect(root().getAttribute("data-palette")).toBe("once");
    expect(stored().palette).toBe("once");
    expect(queryClient.getQueryData<Me>(["me"])!.display!.palette).toBe("once");
    expect(puts(sent)).toHaveLength(1);
  });

  it("is off while previewing someone: the choices, Reset and the appearance menu say why and send nothing", async () => {
    setViewAs(guest.id);
    const sent = stubApi({ ...FAMILY, viewing_as: guest, display: SERVER }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    const reason = await screen.findByText(/not saved while you preview another person/);
    const radio = screen.getByRole<HTMLInputElement>("radio", { name: /^Once/ });
    expect(radio.closest("fieldset")!.disabled).toBe(true);
    expect(radio.closest("fieldset")!.getAttribute("aria-describedby")).toBe(reason.closest("[id]")!.id);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Reset display" }).disabled).toBe(true);
    fireEvent.pointerDown(screen.getAllByRole("button", { name: "Appearance" })[0]!, { button: 0, ctrlKey: false });
    const night = await screen.findByRole("menuitem", { name: "Night" });
    expect(night.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(night);
    await new Promise((resolve) => setTimeout(resolve, 450));
    // The admin's own stored look is still what is painted.
    expect(root().getAttribute("data-mode")).toBe("day");
    expect(puts(sent)).toHaveLength(0);
  });

  it("switches mode and palette from the appearance menu, and saves", async () => {
    const sent = stubApi({ ...OWNER, display: null }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    fireEvent.pointerDown(screen.getAllByRole("button", { name: "Appearance" })[0]!, { button: 0, ctrlKey: false });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Stone" }));
    await waitFor(() => expect(puts(sent)).toHaveLength(1));
    expect(puts(sent)[0]!.body).toEqual({ ...DEFAULT_THEME, palette: "stone" });
  });

  it("previews a chart drawn by the same component the performance pages use", async () => {
    stubApi(OWNER, {});
    renderAt("/settings/display");
    expect(await screen.findByRole("img", { name: /^Sample chart: an invented line against a dashed reference/ })).toBeTruthy();
    expect(screen.getByText(/The figures are invented\./)).toBeTruthy();
  });
});

describe("Display from the command palette", () => {
  const open = async () => {
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    return { input: await screen.findByRole("combobox", { name: "Search Sova" }), palette: screen.getByRole("dialog", { name: "Search and commands" }) };
  };

  it("offers the palettes, fonts and densities that are not in use, and choosing one applies and saves it", async () => {
    const sent = stubApi({ ...OWNER, display: null }, { "/api/v1/me/display": echo, "/api/v1/search*": { q: "", mode: "text", groups: [], searched: [] } });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    const { input, palette } = await open();
    // Not listed until something is typed: the default list stays short.
    expect(within(palette).queryByText("Palette: Once")).toBeNull();
    fireEvent.change(input, { target: { value: ">palette" } });
    const options = (await within(palette).findAllByRole("option")).map((option) => option.textContent);
    expect(options).toEqual(["Palette: SovaBlue-black ink", "Palette: OnceViolet-tinted, violet data", "Palette: CarbonBlack and white only", "Palette: StoneWarm greys, paper by day"]);
    fireEvent.change(input, { target: { value: ">density" } });
    expect((await within(palette).findAllByRole("option")).map((option) => option.textContent)).toEqual(["Density: TightThe most on screen, smaller figures"]);
    fireEvent.change(input, { target: { value: ">fonts system" } });
    await within(palette).findByText("Fonts: System");
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(root().getAttribute("data-font")).toBe("system"));
    await waitFor(() => expect(puts(sent)).toHaveLength(1));
    expect(puts(sent)[0]!.body).toEqual({ ...DEFAULT_THEME, font: "system" });
  });

  it("lists them without running them while previewing, and says why", async () => {
    setViewAs(guest.id);
    const sent = stubApi({ ...FAMILY, viewing_as: guest }, { "/api/v1/me/display": echo });
    renderAt("/settings/display");
    await screen.findByRole("heading", { name: "Display" });
    const { input, palette } = await open();
    fireEvent.change(input, { target: { value: ">palette once" } });
    const option = await within(palette).findByRole("option", { name: /Palette: Once/ });
    expect(option.textContent).toContain("exit the preview first");
    expect(option.getAttribute("aria-disabled")).toBe("true");
    fireEvent.keyDown(input, { key: "Enter" });
    await new Promise((resolve) => setTimeout(resolve, 450));
    expect(root().getAttribute("data-palette")).toBe("geist");
    expect(puts(sent)).toHaveLength(0);
  });
});

const access = (patch: Partial<UserWithAccess["access"]> = {}): UserWithAccess["access"] => ({ sections: [], report_kinds: [], hide_amounts: false, plan_key: "family", overrides: {}, updated_at: null, ...patch });
const PEOPLE: UserWithAccess[] = [
  { id: "u-owner", email: "owner@example.test", display_name: "Owner", role: "owner", is_active: true, access: access({ sections: ["performance", "portfolio"], report_kinds: ["*"], plan_key: "owner" }) },
  { id: "u-guest", email: "guest@example.test", display_name: "Guest Person", role: "family", is_active: true, access: access({ sections: ["performance", "reports"], report_kinds: ["long_term_screen"], hide_amounts: true, overrides: { chat: { enabled: true } }, updated_at: "2026-12-20T08:00:00Z" }) },
  { id: "u-off", email: "old@example.test", display_name: "Former Guest", role: "family", is_active: false, access: access() },
];
const OPTIONS: AccessOptions = {
  grantable: [
    { key: "performance", label: "Performance", contains: "The Desk and strategy returns, in percent." },
    { key: "reports", label: "Reports", contains: "The report kinds granted below." },
  ],
  admin_only: [{ key: "ops", label: "Operations and audit", reason: "Shows the worker, model spend and the audit log." }],
  report_kinds: ["long_term_screen", "stock_ideas"],
  limits: { capabilities: ["chat"], plans: ["family"], delay_hours_max: 168, number_max: 1000, reason_min: 3, reason_max: 500 },
};

describe("Settings, Access (the screen itself is P6)", () => {
  it("says how people are managed until logins arrive and lists them read-only for the owner", async () => {
    const sent = stubApi(OWNER, { "/api/v1/users": PEOPLE, "/api/v1/access/options": OPTIONS });
    renderAt("/settings/access");
    expect(await screen.findByRole("heading", { name: "Access", level: 1 })).toBeTruthy();
    expect(screen.getByText("The Access screen is built together with logins")).toBeTruthy();
    expect(screen.getByText("sova users list")).toBeTruthy();
    expect(screen.getByText(/^sova users access <email>/)).toBeTruthy();

    const people = await screen.findByRole("table", { name: "People and what each sees" });
    const row = (name: string) => within(people).getByText(name).closest("tr")!;
    expect(row("Guest Person").textContent).toContain("Performance, Reports");
    expect(row("Guest Person").textContent).toContain("long_term_screen");
    expect(row("Guest Person").textContent).toContain("hidden");
    expect(row("Owner").textContent).toContain("everything");
    expect(row("Owner").textContent).toContain("(you)");
    expect(row("Former Guest").textContent).toContain("switched off");
    // A person's plan overrides are behind the row's arrow.
    fireEvent.click(within(row("Guest Person")).getByRole("button", { name: "Show plan overrides" }));
    expect(await within(people).findByText("Overrides on top of the family plan")).toBeTruthy();

    expect(await screen.findByText("Shows the worker, model spend and the audit log.")).toBeTruthy();
    // The area is named by the server's label, not by its key.
    expect(screen.getByText("Operations and audit")).toBeTruthy();
    expect(screen.getByText("The Desk and strategy returns, in percent.")).toBeTruthy();
    expect(screen.getByText(/anyone who knows one real figure/)).toBeTruthy();
    // Read-only: nothing on the page edits access, and nothing but GETs was sent.
    expect(screen.queryAllByRole("switch")).toHaveLength(0);
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
    expect(sent.every((request) => request.method === "GET")).toBe(true);
    // "View as" is offered for an active other person only.
    expect(within(people).getAllByRole("button", { name: "View as" })).toHaveLength(1);
    fireEvent.click(within(row("Guest Person")).getByRole("button", { name: "View as" }));
    await waitFor(() => expect(sent.some((request) => request.headers["X-Sova-View-As"] === "u-guest")).toBe(true));
  });

  it("shows an invited person the note only: no list of people is asked for", async () => {
    const sent = stubApi(FAMILY, {});
    renderAt("/settings/access");
    expect(await screen.findByText("The list of people is the owner's")).toBeTruthy();
    expect(screen.getByText("The Access screen is built together with logins")).toBeTruthy();
    // Access is not in their Settings navigation either.
    expect(screen.queryByRole("navigation", { name: "Settings" })).toBeNull();
    expect(sent.some((request) => request.path.includes("/users") || request.path.includes("/access/"))).toBe(false);
  });
});

describe("the preview banner", () => {
  const previewed: Me = { ...FAMILY, sections: ["performance", "reports"], report_kinds: ["long_term_screen"], hide_amounts: true, plan: "family", viewing_as: guest };

  it("says what the previewed person has: plan, sections, report kinds, amounts and chat", async () => {
    setViewAs(guest.id);
    stubApi(previewed, {});
    renderAt("/settings/display");
    const banner = (await screen.findByRole("button", { name: "Exit preview" })).closest('[role="status"]')!;
    expect(banner.querySelector("[data-access]")!.textContent).toBe("Plan: family · Sections: performance, reports · Report kinds: long_term_screen · Amounts: hidden · Chat: not in the plan");
  });

  it("names a plan without intelligence, every report kind, and chat that is off during a preview", () => {
    const words = accessWords({ ...previewed, sections: ["performance"], report_kinds: ["*"], hide_amounts: false, capabilities: { chat: { enabled: true, limits: {} } } });
    expect(words).toEqual(["Plan: family", "Sections: performance", "Intelligence: off in this plan", "Report kinds: all", "Amounts: shown", "Chat: in the plan (off during a preview)"]);
    expect(accessWords({ ...previewed, sections: [], report_kinds: [] })).toContain("Sections: none");
  });
});
