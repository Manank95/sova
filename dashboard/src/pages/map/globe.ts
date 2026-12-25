import { geoContains, geoDistance, geoInterpolate, geoOrthographic, type GeoProjection } from "d3-geo";
import { ARC_STEPS, arcWidth, type GlobeArc } from "./arcs";
import { countryPlaces, NO_DATA, type CountryPlace, type LonLat } from "./geo";
import { tokenReader } from "./look";
import { borders, countryRings, grid, traceLine, traceRing, turnTo, type Turn } from "./sphere";

// The globe: two canvases and one frame loop, outside React. The lower canvas holds the land
// and is drawn again only when the view or the colours change; the upper one holds the arcs,
// the labels and the outline under the pointer. The loop runs while something moves and the
// globe is on screen, and stops otherwise.

export interface GlobeScene {
  /** numeric code -> fill (a token expression). Land not listed has no data. */
  fills: ReadonlyMap<string, string>;
  /** numeric code -> the readout's line. */
  titles: ReadonlyMap<string, string>;
  selected?: string;
  /** Countries named on the globe, most important first; a label that would cover an earlier
   * one is left out. */
  labels: readonly { numeric: string; text: string }[];
  arcs: readonly GlobeArc[];
}

export interface GlobeEvents {
  onSelect: (numeric: string | undefined) => void;
  /** The line under the pointer and where, or null. */
  onHover: (text: string | null, x: number, y: number) => void;
  /** Whether anything moves by itself, for the pause button. */
  onMotion: (moving: boolean) => void;
  /** The wheel turned without the zoom key: say how to zoom. */
  onWheelIgnored: () => void;
}

export const ZOOM = { min: 0.85, max: 7 } as const;
const HOME: { at: LonLat; zoom: number } = { at: [52, 24], zoom: 1 };
const RAD = Math.PI / 180;
/** Degrees per millisecond of the idle turn: one turn in about two minutes. */
const SPIN = 0.003;
/** Motion nobody is steering is drawn at half the screen's rate. */
const IDLE_FRAME = 30;
const FLY_MS = 700;
const CLICK_SLOP = 5;
const MAX_TILT = 78;

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value));
const wrap = (lon: number) => ((((lon + 180) % 360) + 360) % 360) - 180;

/** How close to look at a country: a small one is brought nearer, a large one is not. */
export function zoomFor(radius: number): number {
  return clamp(0.3 / Math.max(radius, 0.01), 1, 2.2);
}

/** The country at a place, or the coloured one a near miss was meant for: some of the
 * countries with the most news are a few pixels wide. */
export function pickCountry(point: LonLat, slop: number, coloured: (numeric: string) => boolean): CountryPlace | undefined {
  const places = countryPlaces();
  const hit = places.find((place) => geoDistance(place.centre, point) <= place.radius && geoContains(place.shape.feature, point));
  if (hit?.shape.numeric && coloured(hit.shape.numeric)) return hit;
  let near: CountryPlace | undefined;
  let best = slop;
  for (const place of places) {
    if (!place.shape.numeric || !coloured(place.shape.numeric)) continue;
    const distance = geoDistance(place.anchor, point);
    if (distance < best) [near, best] = [place, distance];
  }
  return near ?? hit;
}

interface Look {
  colour: (expression: string) => string;
  ocean: string;
  grid: string;
  border: string;
  rim: string;
  shade: string;
  clear: string;
  text: string;
  halo: string;
  family: string;
}

function readLook(): Look {
  const colour = tokenReader();
  return {
    colour,
    ocean: colour("color-mix(in oklab, var(--sv-accent) 7%, var(--sv-bg))"),
    grid: colour("color-mix(in oklab, var(--sv-muted) 14%, transparent)"),
    border: colour("var(--sv-bg)"),
    rim: colour("color-mix(in oklab, var(--sv-muted) 45%, var(--sv-line))"),
    shade: colour("color-mix(in oklab, var(--sv-bg) 55%, transparent)"),
    clear: colour("color-mix(in oklab, var(--sv-bg) 1%, transparent)"),
    text: colour("var(--sv-text)"),
    halo: colour("var(--sv-bg)"),
    family: getComputedStyle(document.documentElement).getPropertyValue("--sv-font-ui").trim(),
  };
}

export class GlobeView {
  private readonly land: CanvasRenderingContext2D;
  private readonly over: CanvasRenderingContext2D;
  private readonly projection: GeoProjection = geoOrthographic();
  private readonly byNumeric = new Map<string, CountryPlace>();
  private readonly cleanup: (() => void)[] = [];

  private scene: GlobeScene = { fills: new Map(), titles: new Map(), labels: [], arcs: [] };
  private look = readLook();
  private width = 0;
  private height = 0;
  private dpr = 1;

  private lon = HOME.at[0];
  private lat = HOME.at[1];
  private zoom: number = HOME.zoom;
  private fly: { from: LonLat; to: LonLat; zoom: [number, number]; start: number; ms: number } | null = null;
  private velocity: [number, number] = [0, 0];

  private reduced = false;
  private playing = true;
  private spinning = true;
  private saidMoving: boolean | null = null;

  private readonly pointers = new Map<number, { x: number; y: number }>();
  private drag: { moved: number; at: number } | null = null;
  private pointer: { x: number; y: number } | null = null;
  private pointerMoved = false;
  private hovered: CountryPlace | null = null;
  private hoveredArc: string | null = null;
  /** Where each arc was last drawn, for the pointer: x, y and visible per point. */
  private readonly drawnArcs = new Map<string, Float64Array>();

  private raf = 0;
  private last = 0;
  private lastDraw = 0;
  private landDirty = true;
  private onScreen = true;

  constructor(
    private readonly landCanvas: HTMLCanvasElement,
    private readonly overCanvas: HTMLCanvasElement,
    private readonly events: GlobeEvents,
  ) {
    const land = landCanvas.getContext("2d");
    const over = overCanvas.getContext("2d");
    if (!land || !over) throw new Error("this browser has no 2D canvas");
    this.land = land;
    this.over = over;
    for (const place of countryPlaces()) if (place.shape.numeric) this.byNumeric.set(place.shape.numeric, place);
    this.listen();
    this.resize();
  }

  // ------------------------------------------------------------------ from the page
  setScene(scene: GlobeScene): void {
    this.scene = scene;
    this.drawnArcs.clear();
    this.landDirty = true;
    this.wake();
  }

  refreshLook(): void {
    this.look = readLook();
    this.landDirty = true;
    this.wake();
  }

  setReduced(reduced: boolean): void {
    this.reduced = reduced;
    this.wake();
  }

  /** The pause button: everything that moves by itself. */
  setPlaying(playing: boolean): void {
    this.playing = playing;
    this.spinning = playing;
    this.wake();
  }

  /** Turns to a country (or a place) and stops the idle turn: the viewer is looking at it. */
  show(target: string | LonLat, animate = true): void {
    const place = typeof target === "string" ? this.byNumeric.get(target) : undefined;
    const to = typeof target === "string" ? place?.anchor : target;
    if (!to) return;
    this.spinning = false;
    this.flyTo(to, place ? Math.max(this.zoom, zoomFor(place.radius)) : this.zoom, animate);
  }

  home(at: LonLat = HOME.at): void {
    this.flyTo(at, HOME.zoom, true);
  }

  zoomBy(factor: number): void {
    this.spinning = false;
    this.flyTo([this.lon, this.lat], clamp(this.zoom * factor, ZOOM.min, ZOOM.max), true, 180);
  }

  resize(): void {
    const { clientWidth, clientHeight } = this.landCanvas;
    this.dpr = Math.min(2, window.devicePixelRatio || 1);
    this.width = clientWidth;
    this.height = clientHeight;
    for (const canvas of [this.landCanvas, this.overCanvas]) {
      canvas.width = Math.round(clientWidth * this.dpr);
      canvas.height = Math.round(clientHeight * this.dpr);
    }
    // Setting a canvas's size clears it: draw in the same task, so no blank frame is shown.
    this.landDirty = true;
    this.draw(performance.now());
    this.wake();
  }

  destroy(): void {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
    this.onScreen = false;
    for (const undo of this.cleanup) undo();
  }

  // --------------------------------------------------------------------- the pointer
  private listen(): void {
    const on = <K extends keyof HTMLElementEventMap>(type: K, run: (event: HTMLElementEventMap[K]) => void, options?: AddEventListenerOptions) => {
      this.overCanvas.addEventListener(type, run, options);
      this.cleanup.push(() => this.overCanvas.removeEventListener(type, run, options));
    };
    const at = (event: MouseEvent) => {
      const box = this.overCanvas.getBoundingClientRect();
      return { x: event.clientX - box.left, y: event.clientY - box.top };
    };
    on("pointerdown", (event) => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      this.overCanvas.setPointerCapture(event.pointerId);
      this.pointers.set(event.pointerId, at(event));
      this.drag = { moved: this.pointers.size > 1 ? Infinity : 0, at: performance.now() };
      this.fly = null;
      this.velocity = [0, 0];
      this.spinning = false;
      this.wake();
    });
    on("pointermove", (event) => {
      const now = at(event);
      const before = this.pointers.get(event.pointerId);
      if (!before || !this.drag) {
        if (event.pointerType === "mouse") {
          this.pointer = now;
          this.pointerMoved = true;
          this.wake();
        }
        return;
      }
      const others = [...this.pointers].filter(([id]) => id !== event.pointerId).map(([, point]) => point);
      this.pointers.set(event.pointerId, now);
      if (others[0]) {
        const span = (point: { x: number; y: number }) => Math.hypot(point.x - others[0]!.x, point.y - others[0]!.y) || 1;
        this.zoom = clamp(this.zoom * (span(now) / span(before)), ZOOM.min, ZOOM.max);
      }
      // One finger, or the middle of two.
      const share = 1 / (others.length + 1);
      const [dx, dy] = [(now.x - before.x) * share, (now.y - before.y) * share];
      this.drag.moved += Math.hypot(dx, dy);
      if (this.drag.moved < CLICK_SLOP) return;
      this.hover(null);
      const perPixel = 1 / (this.radius() * RAD);
      const [turn, tilt] = [-dx * perPixel, dy * perPixel];
      const time = performance.now();
      const dt = Math.max(1, time - this.drag.at);
      this.drag.at = time;
      // Smoothed, so one jumpy event does not throw the globe.
      this.velocity = [this.velocity[0] * 0.6 + (turn / dt) * 0.4, this.velocity[1] * 0.6 + (tilt / dt) * 0.4];
      this.turn(turn, tilt);
      this.wake();
    });
    const end = (event: PointerEvent) => {
      if (!this.pointers.delete(event.pointerId) || !this.drag) return;
      if (this.pointers.size > 0) return;
      const { moved, at: lastMove } = this.drag;
      this.drag = null;
      // Held still before letting go, or less motion wanted: it stays where it was put.
      if (this.reduced || performance.now() - lastMove > 80 || event.type === "pointercancel") this.velocity = [0, 0];
      if (event.type === "pointerup" && moved < CLICK_SLOP) {
        const { x, y } = at(event);
        this.events.onSelect(this.pick(x, y)?.shape.numeric ?? undefined);
      }
      this.wake();
    };
    on("pointerup", end);
    on("pointercancel", end);
    on("pointerleave", () => {
      this.pointer = null;
      this.hover(null);
      this.wake();
    });
    // The wheel scrolls the page, as everywhere else; with Ctrl or Command (which is also what a
    // trackpad pinch sends) it zooms the globe.
    on(
      "wheel",
      (event) => {
        if (!event.ctrlKey && !event.metaKey) return this.events.onWheelIgnored();
        event.preventDefault();
        const delta = event.deltaMode === 1 ? event.deltaY * 16 : event.deltaY;
        this.fly = null;
        this.spinning = false;
        this.zoom = clamp(this.zoom * Math.exp(-clamp(delta, -120, 120) * 0.004), ZOOM.min, ZOOM.max);
        this.landDirty = true;
        this.wake();
      },
      { passive: false },
    );
    const visible = () => this.wake();
    document.addEventListener("visibilitychange", visible);
    this.cleanup.push(() => document.removeEventListener("visibilitychange", visible));
    const size = new ResizeObserver(() => {
      if (this.landCanvas.clientWidth !== this.width || this.landCanvas.clientHeight !== this.height) this.resize();
    });
    size.observe(this.landCanvas);
    this.cleanup.push(() => size.disconnect());
    if (typeof IntersectionObserver !== "undefined") {
      const seen = new IntersectionObserver(([entry]) => {
        this.onScreen = entry?.isIntersecting ?? true;
        this.wake();
      });
      seen.observe(this.landCanvas);
      this.cleanup.push(() => seen.disconnect());
    }
    // A label drawn before its font arrived is drawn again with it.
    void document.fonts?.ready.then(() => this.wake());
  }

  private pick(x: number, y: number): CountryPlace | undefined {
    const [cx, cy, r] = [this.width / 2, this.height / 2, this.radius()];
    if (Math.hypot(x - cx, y - cy) > r) return undefined;
    this.aim();
    const point = this.projection.invert?.([x, y]);
    if (!point || !point.every(Number.isFinite)) return undefined;
    return pickCountry(point, 10 / r, (numeric) => this.scene.fills.has(numeric));
  }

  private pickArc(x: number, y: number): GlobeArc | undefined {
    let best = 6;
    let found: GlobeArc | undefined;
    for (const arc of this.scene.arcs) {
      const drawn = this.drawnArcs.get(arc.key);
      if (!drawn) continue;
      for (let i = 0; i <= ARC_STEPS; i += 1) {
        if (!drawn[i * 3 + 2]) continue;
        const distance = Math.hypot(drawn[i * 3]! - x, drawn[i * 3 + 1]! - y);
        if (distance < best) [best, found] = [distance, arc];
      }
    }
    return found;
  }

  private hover(at: { x: number; y: number } | null): void {
    const arc = at ? this.pickArc(at.x, at.y) : undefined;
    const place = at && !arc ? this.pick(at.x, at.y) : undefined;
    this.hovered = place ?? null;
    this.hoveredArc = arc?.key ?? null;
    this.overCanvas.style.cursor = this.drag ? "grabbing" : place?.shape.numeric ? "pointer" : "grab";
    const text = arc?.title ?? (place && ((place.shape.numeric && this.scene.titles.get(place.shape.numeric)) || `${place.shape.name}: nothing in this view`));
    this.events.onHover(text || null, at?.x ?? 0, at?.y ?? 0);
  }

  // ------------------------------------------------------------------------ the loop
  private radius(): number {
    return Math.max(40, Math.min(this.width, this.height) / 2 - 14) * this.zoom;
  }

  private aim(): void {
    this.projection
      .rotate([-this.lon, -this.lat])
      .scale(this.radius())
      .translate([this.width / 2, this.height / 2]);
  }

  private turn(lon: number, lat: number): void {
    this.lon = wrap(this.lon + lon);
    this.lat = clamp(this.lat + lat, -MAX_TILT, MAX_TILT);
    this.landDirty = true;
  }

  private flyTo(to: LonLat, zoom: number, animate: boolean, ms = FLY_MS): void {
    this.velocity = [0, 0];
    const target: LonLat = [to[0], clamp(to[1], -MAX_TILT, MAX_TILT)];
    if (this.reduced || !animate) {
      this.fly = null;
      [this.lon, this.lat] = target;
      this.zoom = zoom;
      this.landDirty = true;
    } else {
      this.fly = { from: [this.lon, this.lat], to: target, zoom: [this.zoom, zoom], start: performance.now(), ms };
    }
    this.wake();
  }

  /** Moves the view on by `dt`; says what is still moving. */
  private step(now: number, dt: number): "steered" | "idle" | "still" {
    if (this.fly) {
      const t = clamp((now - this.fly.start) / this.fly.ms, 0, 1);
      const eased = 1 - (1 - t) ** 3;
      const [lon, lat] = geoInterpolate(this.fly.from, this.fly.to)(eased);
      this.lon = wrap(lon);
      this.lat = lat;
      this.zoom = this.fly.zoom[0] * (this.fly.zoom[1] / this.fly.zoom[0]) ** eased;
      this.landDirty = true;
      if (t >= 1) this.fly = null;
      return "steered";
    }
    if (this.drag) return "still";
    if (Math.hypot(...this.velocity) > 0.004) {
      this.turn(this.velocity[0] * dt, this.velocity[1] * dt);
      const keep = Math.exp(-dt / 260);
      this.velocity = [this.velocity[0] * keep, this.velocity[1] * keep];
      return "steered";
    }
    this.velocity = [0, 0];
    if (this.turns() && !this.pointer) {
      this.turn(-SPIN * dt, 0);
      return "idle";
    }
    return this.pulses() ? "idle" : "still";
  }

  private turns(): boolean {
    return this.playing && this.spinning && !this.reduced;
  }

  private pulses(): boolean {
    return this.playing && !this.reduced && this.scene.arcs.length > 0;
  }

  private wake(): void {
    if (this.raf || !this.onScreen || document.hidden) return;
    this.last = 0;
    this.raf = requestAnimationFrame(this.frame);
  }

  private readonly frame = (now: number): void => {
    this.raf = 0;
    if (!this.onScreen || document.hidden) return;
    // Nothing is steering and the last frame is recent: wait for the next one.
    const calm = !this.fly && !this.drag && !this.pointerMoved && !this.landDirty && Math.hypot(...this.velocity) <= 0.004;
    if (calm && this.last > 0 && now - this.lastDraw < IDLE_FRAME) {
      this.raf = requestAnimationFrame(this.frame);
      return;
    }
    const dt = this.last > 0 ? Math.min(64, now - this.last) : 16;
    this.last = now;
    const state = this.step(now, dt);
    if (this.pointerMoved && this.pointer && !this.drag) this.hover(this.pointer);
    this.pointerMoved = false;
    this.draw(now);
    const moving = this.turns() || this.pulses();
    if (moving !== this.saidMoving) this.events.onMotion((this.saidMoving = moving));
    if (state !== "still") this.raf = requestAnimationFrame(this.frame);
  };

  // --------------------------------------------------------------------- the drawing
  private draw(now: number): void {
    if (this.width === 0 || this.height === 0) return;
    this.lastDraw = now;
    this.aim();
    if (this.landDirty) this.drawLand();
    this.landDirty = false;
    this.drawOver(now);
  }

  private turned(): Turn {
    return turnTo(this.lon, this.lat, this.width / 2, this.height / 2, this.radius());
  }

  private inView(place: CountryPlace, view: LonLat): boolean {
    return geoDistance(place.centre, view) - place.radius < Math.PI / 2;
  }

  private drawLand(): void {
    const { land: ctx, look, width, height } = this;
    const [cx, cy, r] = [width / 2, height / 2, this.radius()];
    const view: LonLat = [this.lon, this.lat];
    const turn = this.turned();
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, 2 * Math.PI);
    ctx.fillStyle = look.ocean;
    ctx.fill();
    ctx.beginPath();
    for (const line of grid()) traceLine(ctx, line, turn);
    ctx.strokeStyle = look.grid;
    ctx.lineWidth = 1;
    ctx.stroke();
    // One path per colour, not per country.
    const groups = new Map<string, number[]>();
    countryPlaces().forEach((place, index) => {
      if (!this.inView(place, view)) return;
      const fill = (place.shape.numeric && this.scene.fills.get(place.shape.numeric)) || NO_DATA;
      const group = groups.get(fill);
      if (group) group.push(index);
      else groups.set(fill, [index]);
    });
    for (const [fill, group] of groups) {
      ctx.beginPath();
      for (const index of group) for (const ring of countryRings(index)) traceRing(ctx, ring, turn);
      ctx.fillStyle = look.colour(fill);
      ctx.fill();
    }
    ctx.beginPath();
    for (const line of borders()) traceLine(ctx, line, turn);
    ctx.strokeStyle = look.border;
    ctx.lineWidth = 0.7;
    ctx.stroke();
    // Darker towards the edge, as a ball is.
    const shade = ctx.createRadialGradient(cx, cy, r * 0.62, cx, cy, r);
    shade.addColorStop(0, look.clear);
    shade.addColorStop(1, look.shade);
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, 2 * Math.PI);
    ctx.fillStyle = shade;
    ctx.fill();
    ctx.strokeStyle = look.rim;
    ctx.lineWidth = 1;
    ctx.stroke();
  }

  private outline(place: CountryPlace, width: number): void {
    const { over: ctx, look } = this;
    ctx.beginPath();
    const turn = this.turned();
    for (const ring of countryRings(countryPlaces().indexOf(place))) traceLine(ctx, ring, turn);
    ctx.lineJoin = "round";
    ctx.strokeStyle = look.halo;
    ctx.lineWidth = width + 2;
    ctx.stroke();
    ctx.strokeStyle = look.text;
    ctx.lineWidth = width;
    ctx.stroke();
  }

  private drawOver(now: number): void {
    const { over: ctx, width, height } = this;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    if (this.hovered) this.outline(this.hovered, 1.2);
    const selected = this.scene.selected ? this.byNumeric.get(this.scene.selected) : undefined;
    if (selected) {
      this.outline(selected, 1.8);
      // Too small for an outline to be seen: a ring around it.
      if (selected.radius * this.radius() < 9) {
        const point = this.projection(selected.anchor);
        const near = geoDistance(selected.anchor, [this.lon, this.lat]) < Math.PI / 2;
        if (point && near) {
          ctx.beginPath();
          ctx.arc(point[0], point[1], 12, 0, 2 * Math.PI);
          ctx.stroke();
        }
      }
    }
    for (const arc of this.scene.arcs) this.drawArc(arc, now);
    this.drawLabels();
  }

  /** The arc's points on the screen. A point behind the globe is seen only beyond its rim. */
  private placeArc(arc: GlobeArc): Float64Array {
    const out = this.drawnArcs.get(arc.key) ?? new Float64Array((ARC_STEPS + 1) * 3);
    this.drawnArcs.set(arc.key, out);
    const { cx, cy, r, sinLon, cosLon, sinLat, cosLat } = this.turned();
    const { points } = arc.path;
    for (let i = 0; i <= ARC_STEPS; i += 1) {
      const [x, y, z] = [points[i * 3]!, points[i * 3 + 1]!, points[i * 3 + 2]!];
      const towards = x * cosLon + y * sinLon;
      const right = y * cosLon - x * sinLon;
      const up = z * cosLat - towards * sinLat;
      const depth = towards * cosLat + z * sinLat;
      out[i * 3] = cx + right * r;
      out[i * 3 + 1] = cy - up * r;
      out[i * 3 + 2] = depth > 0 || Math.hypot(right, up) > 1 ? 1 : 0;
    }
    return out;
  }

  private drawArc(arc: GlobeArc, now: number): void {
    const { over: ctx, look } = this;
    const at = this.placeArc(arc);
    const near = this.hoveredArc === arc.key;
    // Dashes for a link a model inferred, about as long on the screen at any zoom.
    const step = (arc.path.length * this.radius()) / ARC_STEPS;
    const [dash, gap] = [Math.max(1, Math.round(9 / step)), Math.max(1, Math.round(5 / step))];
    // With an arc under the pointer or a country chosen, the other links step back.
    const { selected } = this.scene;
    const faded = this.hoveredArc ? !near : Boolean(selected) && !arc.ends.includes(selected!);
    const stroke = (extra: number, colour: string) => {
      ctx.strokeStyle = colour;
      ctx.lineCap = arc.kind === "inferred" ? "butt" : "round";
      for (let i = 0; i < ARC_STEPS; i += 1) {
        if (arc.kind === "inferred" && i % (dash + gap) >= dash) continue;
        if (!at[i * 3 + 2] || !at[i * 3 + 5]) continue;
        ctx.beginPath();
        ctx.moveTo(at[i * 3]!, at[i * 3 + 1]!);
        ctx.lineTo(at[i * 3 + 3]!, at[i * 3 + 4]!);
        ctx.lineWidth = arcWidth(arc.count, arc.twoWay, (i + 0.5) / ARC_STEPS) + extra + (near ? 1.2 : 0);
        ctx.stroke();
      }
    };
    ctx.globalAlpha = faded ? 0.15 : 0.5;
    stroke(2, look.halo);
    ctx.globalAlpha = faded ? 0.3 : 0.95;
    stroke(0, look.text);
    if (this.pulses()) {
      const beat = (now / (1600 + 900 * arc.path.length)) % 1;
      this.drawPulse(at, beat);
      if (arc.twoWay) this.drawPulse(at, 1 - beat);
    }
    ctx.globalAlpha = 1;
  }

  private drawPulse(at: Float64Array, t: number): void {
    const { over: ctx, look } = this;
    const step = Math.min(ARC_STEPS - 1, Math.floor(t * ARC_STEPS));
    if (!at[step * 3 + 2] || !at[step * 3 + 5]) return;
    const part = t * ARC_STEPS - step;
    const x = at[step * 3]! + (at[step * 3 + 3]! - at[step * 3]!) * part;
    const y = at[step * 3 + 1]! + (at[step * 3 + 4]! - at[step * 3 + 1]!) * part;
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, 2 * Math.PI);
    ctx.fillStyle = look.text;
    ctx.fill();
    ctx.strokeStyle = look.halo;
    ctx.lineWidth = 1.5;
    ctx.stroke();
  }

  private drawLabels(): void {
    const { over: ctx, look } = this;
    const taken: [number, number, number, number][] = [];
    ctx.font = `600 12px ${look.family}`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineJoin = "round";
    for (const { numeric, text } of this.scene.labels) {
      const place = this.byNumeric.get(numeric);
      if (!place) continue;
      const depth = Math.cos(geoDistance(place.anchor, [this.lon, this.lat]));
      if (depth < 0.25) continue;
      const point = this.projection(place.anchor);
      if (!point) continue;
      const half = ctx.measureText(text).width / 2 + 4;
      // On a country wide enough to hold its name; above a smaller one.
      const inside = place.radius * this.radius() > half;
      const [x, y] = [point[0], point[1] - (inside ? 0 : 12)];
      const box: [number, number, number, number] = [x - half, y - 9, x + half, y + 9];
      if (taken.some((other) => box[0] < other[2] && box[2] > other[0] && box[1] < other[3] && box[3] > other[1])) continue;
      taken.push(box);
      ctx.globalAlpha = clamp((depth - 0.25) / 0.2, 0, 1);
      ctx.strokeStyle = look.halo;
      ctx.lineWidth = 3.5;
      ctx.strokeText(text, x, y);
      ctx.fillStyle = look.text;
      ctx.fillText(text, x, y);
    }
    ctx.globalAlpha = 1;
  }
}
