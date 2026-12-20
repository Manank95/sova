import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useState } from "react";
import { ApiError } from "../api/client";
import { explainError, isInvalidRequest } from "../api/errors";
import { reportQuery } from "../api/intel";
import type { ReportOut } from "../api/types";
import { formatStamp } from "../lib/format";
import { Button, EmptyState, ErrorState, SkeletonRows } from "../ui";
import { Markdown } from "../ui/lazy";
import { AskButton } from "../shell/chat/ChatUi";
import { useMe } from "../shell/MeContext";
import { PLAIN_TEXT_FROM, withoutSection, withoutTitle } from "./reports/reportBody";
import { kindLabel, reportDay, sizeWords } from "./reports/reportRef";

const route = getRouteApi("/reports/$kind/$date");
const LINK = "text-accent underline underline-offset-2";

/** The writer's own "what changed" lines, lifted above the report. Plain text lines. */
const CHANGES_SHOWN = 6;

function Changes({ report }: { report: ReportOut }) {
  const changes = report.changes ?? [];
  const [all, setAll] = useState(false);
  if (changes.length === 0) return null;
  const shown = all ? changes : changes.slice(0, CHANGES_SHOWN);
  return (
    <aside aria-label="Changes since the last report" className="max-w-measure rounded-panel border border-line bg-raised p-pad print:border-line">
      <h2 className="m-0 text-ui font-semibold">Changes since the last report</h2>
      {report.changes_from && <p className="m-0 text-data text-muted">From the report's own section "{report.changes_from}"{report.previous_date ? `; the last report is ${reportDay(report.previous_date)}` : ""}.</p>}
      <ul className="m-0 mt-1.5 flex list-disc flex-col gap-1 pl-5 text-ui">
        {shown.map((line, index) => {
          // The writer marks a detail under the line above with a leading dash.
          const detail = line.startsWith("- ");
          return (
            <li key={index} className={detail ? "ml-4 list-[circle] break-words text-muted" : "break-words"}>
              {detail ? line.slice(2) : line}
            </li>
          );
        })}
      </ul>
      {changes.length > CHANGES_SHOWN && (
        <button type="button" aria-expanded={all} onClick={() => setAll((open) => !open)} className="mt-1.5 text-data text-accent underline underline-offset-2 print:hidden">
          {all ? "Show fewer" : `Show all ${changes.length} lines`}
        </button>
      )}
    </aside>
  );
}

function Neighbour({ report, date, children }: { report: ReportOut; date: string | null | undefined; children: string }) {
  if (!date) return <span className="text-muted">{children}: none</span>;
  return (
    <Link to="/reports/$kind/$date" params={{ kind: report.kind, date }} search={{ market: report.market ?? undefined }} className={LINK}>
      {children}: {reportDay(date)}
    </Link>
  );
}

/**
 * One report, set for reading: the serif at a 68-character measure through `ui/Markdown`,
 * which renders no raw HTML and fetches no image. Printing drops the shell and sets black on
 * white (styles/print.css).
 */
export default function Report() {
  const { kind, date } = route.useParams();
  const search = route.useSearch();
  const allowed = useMe().sections.includes("reports");
  const { data, error, isPending, refetch } = useQuery({ ...reportQuery(kind, date, search.market, search.variant), enabled: allowed });
  const crumb = (
    <nav aria-label="Breadcrumb" className="text-data text-muted print:hidden">
      <Link to="/reports" className="underline underline-offset-2 hover:text-text">
        Reports
      </Link>
      {" / "}
      <Link to="/reports" search={{ kind }} className="underline underline-offset-2 hover:text-text">
        {kindLabel(kind)}
      </Link>
    </nav>
  );
  if (!allowed) {
    return (
      <EmptyState icon="lock" title="Reports are not part of your access">
        The owner can grant the reports section, and the report kinds you may read, with the sova users access command (in a terminal).
      </EmptyState>
    );
  }
  if (isPending) {
    return (
      <div className="flex flex-col gap-gap p-pad">
        {crumb}
        <h1 className="sr-only">Report</h1>
        <SkeletonRows rows={10} label="Loading the report" />
      </div>
    );
  }
  if (error instanceof ApiError && error.status === 413) {
    return (
      <div className="p-pad">
        {crumb}
        <EmptyState title="This report is too large to show here" action={<Link to="/reports" search={{ kind }} className={LINK}>See the other {kindLabel(kind).toLowerCase()} reports</Link>}>
          The file is far beyond the size of a report, so the API does not send it. It is still on disk in the strategy's report directory.
        </EmptyState>
      </div>
    );
  }
  if (error instanceof ApiError && error.status === 404) {
    return (
      <div className="p-pad">
        {crumb}
        <EmptyState title={`There is no ${kindLabel(kind).toLowerCase()} report for ${reportDay(date)}`} action={<Link to="/reports" search={{ kind }} className={LINK}>See the reports that exist</Link>}>
          The date or market in the link may be wrong, that run wrote no report, or this kind of report is not shared with your account.
        </EmptyState>
      </div>
    );
  }
  if (error) {
    return (
      <div className="p-pad">
        {crumb}
        <ErrorState explanation={explainError(error, "This report")} onRetry={isInvalidRequest(error) ? undefined : () => void refetch()}>
          <Link to="/reports" className={LINK}>
            Back to all reports
          </Link>
        </ErrorState>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-gap p-pad">
      {crumb}
      <header className="flex flex-wrap items-end gap-x-4 gap-y-2">
        <div className="min-w-0 flex-1">
          <h1 className="m-0 text-title font-semibold break-words">{data.title}</h1>
          <p className="m-0 font-data text-data text-muted">
            {kindLabel(data.kind)}, {reportDay(data.date)}
            {data.market && `, ${data.market}`}
            {data.variant && `, ${data.variant}`}, written {formatStamp(data.modified_at)}, {sizeWords(data.size_bytes)}
            {data.strategy && (
              <>
                {", by "}
                <Link to="/strategies/$key" params={{ key: data.strategy }} search={{ tab: "reports" }} className="underline underline-offset-2 print:no-underline">
                  {data.strategy}
                </Link>
              </>
            )}
          </p>
        </div>
        <AskButton refs={[{ kind: "report", id: data.id }]} className="print:hidden" />
        <Button onClick={() => window.print()} className="print:hidden">
          Print
        </Button>
      </header>
      <nav aria-label="Other dates" className="flex flex-wrap gap-x-6 gap-y-1 text-data print:hidden">
        <Neighbour report={data} date={data.previous_date}>
          Previous
        </Neighbour>
        <Neighbour report={data} date={data.next_date}>
          Next
        </Neighbour>
      </nav>
      <Changes report={data} />
      <article className="rounded-panel border border-line bg-surface px-pad py-6 sm:px-8 print:border-0 print:p-0">
        {data.markdown.length > PLAIN_TEXT_FROM ? (
          <>
            <p role="note" className="m-0 mb-3 text-data text-muted">
              Large report shown as plain text: at {sizeWords(data.size_bytes)} it is too big to lay out as a document without holding up the page.
            </p>
            <pre data-plain className="m-0 font-data text-data break-words whitespace-pre-wrap">{data.markdown}</pre>
          </>
        ) : (
          // The title is this page's heading and the changes sit in the box above: neither is
          // repeated at the top of the body.
          <Markdown source={withoutSection(withoutTitle(data.markdown), (data.changes ?? []).length > 0 ? data.changes_from : null)} />
        )}
      </article>
    </div>
  );
}
