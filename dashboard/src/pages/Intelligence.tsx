import { Navigate } from "@tanstack/react-router";
import { useMe } from "../shell/MeContext";
import { hasIntelligence } from "../shell/nav";
import { EmptyState } from "../ui";
import { intelPagesFor } from "./intel/sections";

/** `/intelligence`: the first sub-page the viewer's sections allow. */
export default function Intelligence() {
  const me = useMe();
  // Without intelligence there is no Intelligence area to land in (the map stays a link away).
  const first = hasIntelligence(me) ? intelPagesFor(me)[0] : undefined;
  if (first) return <Navigate to={first.to} replace />;
  return (
    <EmptyState icon="lock" title={hasIntelligence(me) ? "Intelligence is not part of your access" : "Your plan does not include intelligence"}>
      {hasIntelligence(me) ? "It needs the calls, themes or news section, which the owner grants with the sova users access command (in a terminal)." : "Calls, themes and news are switched off for this plan. The owner can change the plan with the sova users access command (in a terminal)."}
    </EmptyState>
  );
}
