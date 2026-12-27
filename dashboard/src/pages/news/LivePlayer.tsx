import { useState } from "react";
import { cx, IconButton, Panel, Segmented, Skeleton } from "../../ui";

// Channels among our news sources whose live stream may be shown on another site (checked
// 2026-12-27). CNBC's is a documentary loop; CNBC-TV18 and ET Now do not allow it.
const CHANNELS = [
  { value: "bloomberg", label: "Bloomberg", channel: "UCIALMKvObZNtJ6AmdCLP7Lg" },
  { value: "yahoo", label: "Yahoo Finance", channel: "UCEAZeUIeJs0IjQiqTCdVSIg" },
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
    <Panel
      title="Live news video"
      hint="Streams from YouTube, which sees that this browser is watching."
      actions={
        <>
          <Segmented label="Channel" value={channel} onChange={setChannel} options={CHANNELS} />
          <IconButton icon="close" label="Close the video" autoFocus onClick={onClose} />
        </>
      }
    >
      <div className="relative mx-auto aspect-video w-full max-w-[52rem]">
        {loaded !== channel && <Skeleton className="absolute inset-0 size-full" />}
      <iframe
        key={chosen.channel}
        title={`${chosen.label}, live`}
        src={`https://www.youtube-nocookie.com/embed/live_stream?channel=${chosen.channel}&autoplay=1`}
        allow="autoplay; encrypted-media; fullscreen; picture-in-picture"
        sandbox="allow-scripts allow-same-origin allow-presentation"
        referrerPolicy="strict-origin-when-cross-origin"
        onLoad={() => setLoaded(channel)}
        className={cx("absolute inset-0 block size-full border-0", loaded !== channel && "opacity-0")}
      />
      </div>
      <p className="m-0 mx-auto mt-2 max-w-[52rem] text-data text-muted">
        Nothing playing? The channel may be off the air.{" "}
        <a href={`https://www.youtube.com/channel/${chosen.channel}/live`} target="_blank" rel="noopener noreferrer" className="text-accent underline underline-offset-2">
          Open {chosen.label} on YouTube
        </a>
      </p>
    </Panel>
  );
}
