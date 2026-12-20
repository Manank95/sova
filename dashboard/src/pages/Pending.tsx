import { EmptyState, type IconName } from "../ui";

interface PendingProps {
  title: string;
  milestone: string;
  icon: IconName;
  /** What the screen will show once built. */
  body: string;
}

/** A destination whose screen is not built yet. It says which milestone builds it. */
export default function Pending({ title, milestone, icon, body }: PendingProps) {
  return (
    <div className="p-pad">
      <h1 className="m-0 px-6 pt-4 text-title font-semibold">{title}</h1>
      <EmptyState icon={icon} title={`${title} is built in milestone ${milestone}`}>
        {body}
      </EmptyState>
    </div>
  );
}
