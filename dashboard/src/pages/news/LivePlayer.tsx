import { useState } from "react";
import { cx, IconButton, Panel, Segmented, Skeleton } from "../../ui";

// Channels among our news sources whose live stream may be shown on another site (checked
// 2026-12-27). CNBC's is a documentary loop; CNBC-TV18 and ET Now do not allow it.
const CHANNELS = [
  { value: "bloomberg", label: "Bloomberg", channel: "UCIALMKvObZNtJ6AmdCLP7Lg" },
  { value: "yahoo", label: "Yahoo", channel: "UCEAZeUIeJs0IjQiqTCdVSIg" },
  { value: "aljazeera", label: "Al Jazeera", channel: "UCNye-wNBqNL5ZzHSJj3l8Bg" },
] as const;
type Channel = (typeof CHANNELS)[number]["value"];

/** Live news video. It exists only while it is open: nothing is asked of the video site before,
 * and closing it stops the stream. The frame is YouTube's own page, kept to playing: it cannot
 * open windows, move this page or read it. */
export default function LivePlayer({ onClose }: { onClose: () => void }) {
  const [channel, setChannel] = useState<Channel>("bloomberg");
  const [loaded, setLoaded] = useState<string | null>(null);
  const chosen = CHANNELS.find((entry) => entry.value === channel)!;
  return (
    <Panel title="Live news" actions={<IconButton icon="close" label="Close the video" autoFocus onClick={onClose} />} flush>
      <div className="relative aspect-video w-full bg-bg">
        {loaded !== channel && <Skeleton className="absolute inset-0 size-full" />}
        <iframe
          key={chosen.channel}
          title={`${chosen.label}, live`}
          src={`https://www.youtube-nocookie.com/embed/live_stream?channel=${chosen.channel}&autoplay=1`}
          allow="autoplay; encrypted-media; fullscreen; picture-in-picture"
          allowFullScreen
          sandbox="allow-scripts allow-same-origin allow-presentation"
          referrerPolicy="strict-origin-when-cross-origin"
          onLoad={() => setLoaded(channel)}
          className={cx("absolute inset-0 block size-full border-0", loaded !== channel && "opacity-0")}
        />
      </div>
      <div className="flex flex-col items-start gap-2 px-pad py-item">
        <Segmented label="Channel" value={channel} onChange={setChannel} options={CHANNELS} />
        <p className="m-0 text-data text-muted">
          From YouTube, which sees that you are watching. Not playing?{" "}
          <a href={`https://www.youtube.com/channel/${chosen.channel}/live`} target="_blank" rel="noopener noreferrer" className="text-accent underline underline-offset-2">
            Open it there
          </a>
        </p>
      </div>
    </Panel>
  );
}
