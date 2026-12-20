import { computeLayout, type LayoutInput } from "./layout";

// The layout off the main thread: one message in (the graph), one message out (positions
// and communities). Nothing is fetched here.
interface WorkerScope {
  onmessage: ((event: MessageEvent<{ id: number; input: LayoutInput }>) => void) | null;
  postMessage: (message: unknown) => void;
}
const scope = self as unknown as WorkerScope;
scope.onmessage = (event) => {
  const { id, input } = event.data;
  try {
    scope.postMessage({ id, ...computeLayout(input) });
  } catch (error) {
    scope.postMessage({ id, error: String(error) });
  }
};
