import { useState } from "react";
import { IconButton, Panel, Segmented } from "../../ui";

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
  const chosen = CHANNELS.find((entry) => entry.value === channel)!;
  return (
    <Panel
      title="Live news video"
      hint="Streams from YouTube, which sees that this browser is watching."
      actions={
        <>
          <Segmented label="Channel" value={channel} onChange={setChannel} options={CHANNELS} />
          <IconButton icon="close" label="Close the video" onClick={onClose} />
        </>
      }
    >
      <iframe
        key={chosen.channel}
        title={`${chosen.label}, live`}
        src={`https://www.youtube-nocookie.com/embed/live_stream?channel=${chosen.channel}&autoplay=1`}
        allow="autoplay; encrypted-media; fullscreen; picture-in-picture"
        sandbox="allow-scripts allow-same-origin allow-presentation"
        referrerPolicy="strict-origin-when-cross-origin"
        className="mx-auto block aspect-video w-full max-w-[52rem] border-0 bg-bg"
      />
    </Panel>
  );
}
