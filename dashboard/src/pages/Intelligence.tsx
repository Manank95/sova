import { Navigate } from "@tanstack/react-router";
import { useMe } from "../shell/MeContext";
import { hasIntelligence } from "../shell/nav";
import { EmptyState } from "../ui";
import { intelPagesFor } from "./intel/sections";

/** `/intelligence`: the first sub-page the viewer's sections allow. */
export default function Intelligence() {
  const me = useMe();
  const first = intelPagesFor(me)[0];
  if (first) return <Navigate to={first.to} replace />;
  return (
    <EmptyState icon="lock" title={hasIntelligence(me) ? "Intelligence is not part of your access" : "Your plan does not include intelligence"}>
      {hasIntelligence(me) ? "It needs the calls, themes or news section, which the owner grants in Settings, Access." : "Calls, themes and news are switched off for this plan. The owner can change the plan in Settings, Access."}
    </EmptyState>
  );
}
