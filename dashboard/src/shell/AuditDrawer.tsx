import { lazy, Suspense } from "react";
import { Drawer, SkeletonRows } from "../ui";
import { NOUN, useChainParam } from "./audit/chainRef";
import { AskButton } from "./chat/ChatUi";

const Chain = lazy(() => import("./audit/Chain"));

/**
 * The one audit drawer (plan §6.6): why a row exists, from the document that started it to the
 * lot it ended in. Its address is the `chain` search param, so it opens over any page and the
 * link can be shared.
 */
export function AuditDrawer() {
  const { current, close } = useChainParam();
  if (!current) return null;
  return (
    <Drawer
      open
      onOpenChange={(open) => !open && close()}
      title={`Why this ${(Object.hasOwn(NOUN, current.kind) ? NOUN[current.kind] : "row")} exists`}
      description="From the source document to the lot, in the order it happened."
      // The drawer covers the page, so asking closes it: the chat opens with this row pinned.
      actions={
        <span onClick={close}>
          <AskButton refs={[current]} />
        </span>
      }
    >
      <Suspense fallback={<SkeletonRows rows={6} label="Loading the audit chain" />}>
        <Chain key={`${current.kind}:${current.id}`} target={current} />
      </Suspense>
    </Drawer>
  );
}
