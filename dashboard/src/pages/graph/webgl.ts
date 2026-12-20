let cached: boolean | undefined;

/** WebGL 2 is there: sigma 4 needs it, and its rendering module touches it as it loads, so
 * the page asks before it fetches the canvas chunk at all. Asked once per page load: each
 * probe creates a WebGL context, and browsers keep only a handful alive. */
export function webglAvailable(): boolean {
  if (cached !== undefined) return cached;
  if (typeof window === "undefined" || typeof WebGL2RenderingContext === "undefined") return (cached = false);
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2");
    cached = gl !== null;
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
  } catch {
    cached = false;
  }
  return cached;
}

/** The section the graph needs to start from a node of each type (the server's rule). */
export const START_SECTION = { event: "news", entity: "news", theme: "themes", prediction: "calls" } as const;
