import { Button, Icon } from "../ui";
import { useMe } from "./MeContext";
import { useViewAs } from "./UserMenu";

/** Stays on screen for as long as an admin is previewing another user's access. */
export function ViewAsBanner() {
  const me = useMe();
  const viewAs = useViewAs();
  if (!me.viewing_as) return null;
  return (
    <div role="status" className="flex flex-wrap items-center gap-x-3 gap-y-1 bg-signal px-3 py-1 text-ui text-signal-ink">
      <Icon name="eye" className="shrink-0" />
      <span className="min-w-0 flex-1">
        <span className="font-semibold">Previewing as {me.viewing_as.display_name}.</span> Every screen shows exactly what they
        would see.
      </span>
      <Button variant="secondary" onClick={() => viewAs(null)}>
        Exit preview
      </Button>
    </div>
  );
}
