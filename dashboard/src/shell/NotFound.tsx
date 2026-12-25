import { Link } from "@tanstack/react-router";
import { EmptyState, PageHeader } from "../ui";

/** An address no page has: said inside the shell, with a way on. */
export function NotFound() {
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader title="Page not found" />
      <EmptyState title="Nothing lives at this address">
        The link may be old or mistyped. Go to{" "}
        <Link to="/" className="text-accent underline underline-offset-2">
          the Desk
        </Link>
        , or search for what you were after.
      </EmptyState>
    </div>
  );
}
