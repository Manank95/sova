import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { applyActivity } from "../api/activity";
import { startActivityFeed, type FeedStatus } from "../api/activityFeed";

/**
 * Keeps the screens live: each new activity item updates the timeline and refetches the query
 * groups named by its topics. `identity` restarts the feed when the viewer changes (view-as).
 */
export function useActivityFeed(identity: string): FeedStatus {
  const client = useQueryClient();
  const [status, setStatus] = useState<FeedStatus>("connecting");
  useEffect(
    () => startActivityFeed({ onItem: (item) => applyActivity(client, item), onStatus: setStatus }),
    [client, identity],
  );
  return status;
}
