import { useQuery } from "@tanstack/react-query";
import { getRouteApi, Link } from "@tanstack/react-router";
import { useState } from "react";
import { ApiError } from "../api/client";
import { explainError, isInvalidRequest } from "../api/errors";
import { reportQuery } from "../api/intel";
import type { ReportOut } from "../api/types";
import { formatStamp } from "../lib/format";
import { Breadcrumbs, Button, cx, Disclosure, EmptyState, ErrorState, PageHeader, SkeletonRows, type Crumb } from "../ui";
import type { MarkdownHeading } from "../ui/Markdown";
import { Markdown } from "../ui/lazy";
import { AskButton } from "../shell/chat/ChatUi";
import { useMe } from "../shell/MeContext";
import { useStrategyName } from "./portfolio/names";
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
    <aside aria-label="Changes since the last report" className="rounded-panel border border-line bg-raised p-pad">
      <h2 className="m-0 text-ui font-semibold">Changes since the last report</h2>
      {report.changes_from && <p className="m-0 text-data text-muted">From the report's own section "{report.changes_from}"{report.previous_date ? `; the last report is ${reportDay(report.previous_date)}` : ""}.</p>}
      <ul className={cx("m-0 mt-2 list-disc pl-5 text-ui print:columns-1", shown.length > 1 && "@min-[56rem]:columns-2 @min-[56rem]:gap-x-10")}>
        {shown.map((line, index) => {
          // The writer marks a detail under the line above with a leading dash.
          const detail = line.startsWith("- ");
          return (
            <li key={index} className={cx("mb-1 break-inside-avoid break-words", detail && "ml-4 list-[circle] text-muted")}>
              {detail ? line.slice(2) : line}
            </li>
          );
        })}
      </ul>
      {changes.length > CHANGES_SHOWN && (
        <Button variant="ghost" aria-expanded={all} onClick={() => setAll((open) => !open)} className="mt-1 -ml-2 print:hidden">
          {all ? "Show fewer" : `Show all ${changes.length} lines`}
        </Button>
      )}
    </aside>
  );
}

/** The document's headings as a list to jump by. Beside the report where the page is wide
 * enough, where it stays in view; a narrower page has it folded above the report. */
function Contents({ headings }: { headings: readonly MarkdownHeading[] }) {
  const top = Math.min(...headings.map((heading) => heading.level));
  const list = (
    <ul className="m-0 flex list-none flex-col border-l border-line p-0">
      {headings
        .filter((heading) => heading.level <= top + 1)
        .map((heading, index) => (
          <li key={index}>
            <button type="button" onClick={heading.show} className={cx("block w-full py-1 pr-1 text-left text-data break-words text-muted hover:text-text", heading.level === top ? "pl-3" : "pl-6")}>
              <span className="line-clamp-2">{heading.text}</span>
            </button>
          </li>
        ))}
    </ul>
  );
  return (
    <>
      <nav aria-label="On this page" className="sticky top-pad hidden max-h-[calc(100dvh-8rem)] w-52 shrink-0 self-start overflow-y-auto @min-[70rem]:block print:hidden">
        <p className="m-0 mb-2 text-data font-semibold">On this page</p>
        {list}
      </nav>
      <Disclosure boxed summary="On this page" className="@min-[70rem]:hidden print:hidden">
        {list}
      </Disclosure>
    </>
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

/** A contents list helps from this many headings. */
const CONTENTS_FROM = 3;

/**
 * One report over the full width of the page: its sections as cards through `ui/Markdown`,
 * which renders no raw HTML and fetches no image. Printing drops the shell and sets black on
 * white (styles/print.css).
 */
export default function Report() {
  const { kind, date } = route.useParams();
  const search = route.useSearch();
  const nameOf = useStrategyName();
  const allowed = useMe().sections.includes("reports");
  const { data, error, isPending, refetch } = useQuery({ ...reportQuery(kind, date, search.market, search.variant), enabled: allowed });
  const [headings, setHeadings] = useState<MarkdownHeading[]>([]);
  const crumbs: Crumb[] = [
    { label: "Reports", to: "/reports" },
    { label: kindLabel(kind), to: `/reports?kind=${encodeURIComponent(kind)}` },
  ];
  const crumb = <Breadcrumbs crumbs={crumbs} />;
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
  const contents = headings.length >= CONTENTS_FROM;
  return (
    <div className="flex flex-col gap-gap p-pad">
      <PageHeader
        title={data.title}
        crumbs={crumbs}
        meta={
          <span>
            {reportDay(data.date)}
            {data.market && `, ${data.market}`}
            {data.variant && `, ${data.variant}`}
            {data.strategy && (
              <>
                {", by "}
                <Link to="/strategies/$key" params={{ key: data.strategy }} search={{ tab: "reports" }} className="underline underline-offset-2 hover:text-text print:no-underline">
                  {nameOf(data.strategy)}
                </Link>
              </>
            )}
            , written {formatStamp(data.modified_at)}, {sizeWords(data.size_bytes)}
          </span>
        }
      />
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2 print:hidden">
        <nav aria-label="Other dates" className="flex flex-1 flex-wrap gap-x-6 gap-y-1 text-data">
          <Neighbour report={data} date={data.previous_date}>
            Previous
          </Neighbour>
          <Neighbour report={data} date={data.next_date}>
            Next
          </Neighbour>
        </nav>
        <div className="flex items-center gap-2">
          <AskButton refs={[{ kind: "report", id: data.id }]} />
          <Button icon="print" onClick={() => window.print()}>
            Print
          </Button>
        </div>
      </div>
      <Changes report={data} />
      <div className="flex flex-col gap-gap @min-[70rem]:flex-row-reverse @min-[70rem]:gap-6">
        {contents && <Contents headings={headings} />}
        <article className="min-w-0 flex-1">
          {data.markdown.length > PLAIN_TEXT_FROM ? (
            <div className="rounded-panel border border-line bg-surface p-pad print:border-0 print:p-0">
              <p role="note" className="m-0 mb-3 text-data text-muted">
                Large report shown as plain text: at {sizeWords(data.size_bytes)} it is too big to lay out as a document without holding up the page.
              </p>
              <pre data-plain className="m-0 font-data text-data break-words whitespace-pre-wrap">{data.markdown}</pre>
            </div>
          ) : (
            // The title is this page's heading and the changes sit in the box above: neither is
            // repeated at the top of the body.
            <Markdown sections onHeadings={setHeadings} source={withoutSection(withoutTitle(data.markdown), (data.changes ?? []).length > 0 ? data.changes_from : null)} />
          )}
        </article>
      </div>
    </div>
  );
}
