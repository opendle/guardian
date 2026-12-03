// Runs in the YouTube page main world. YouTube keeps stale <meta> and inline JSON after SPA
// navigation; the player and the Polymer page data are current. Sends them to the isolated
// content script as a JSON string (objects do not cross worlds).
import type { YouTubeLive } from "./extract";

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | undefined => (v && typeof v === "object" ? (v as Obj) : undefined);
const str = (v: unknown): string | undefined => (typeof v === "string" && v ? v : undefined);
const handle = (u: string | undefined) => (u ? /\/(@[^/?#]+)/.exec(u)?.[1] : undefined);

interface Player extends HTMLElement {
  getPlayerResponse?: () => unknown;
}

function currentVideoId(): string | undefined {
  const u = new URL(location.href);
  if (u.pathname === "/watch") return u.searchParams.get("v") ?? undefined;
  return /^\/shorts\/([^/?#]+)/.exec(u.pathname)?.[1];
}

function readVideo(videoId: string): YouTubeLive["video"] | undefined {
  for (const el of Array.from(document.querySelectorAll<Player>(".html5-video-player"))) {
    let pr: Obj | undefined;
    try {
      pr = obj(el.getPlayerResponse?.());
    } catch {
      continue;
    }
    const vd = obj(pr?.videoDetails);
    if (!vd || vd.videoId !== videoId) continue;
    const mf = obj(obj(pr?.microformat)?.playerMicroformatRenderer);
    const len = parseInt(str(vd.lengthSeconds) ?? "", 10);
    return {
      video_id: videoId,
      channel_id: str(vd.channelId),
      channel_name: str(vd.author),
      channel_handle: handle(str(mf?.ownerProfileUrl)),
      duration_seconds: Number.isFinite(len) ? len : undefined,
      is_live: vd.isLive === true || obj(mf?.liveBroadcastDetails)?.isLiveNow === true,
      title: str(vd.title),
    };
  }
  return undefined;
}

function readChannel(): YouTubeLive["channel"] | undefined {
  const browse = document.querySelector("ytd-browse:not([hidden])") as (HTMLElement & { data?: unknown }) | null;
  const md = obj(obj(obj(browse?.data)?.metadata)?.channelMetadataRenderer);
  if (!md) return undefined;
  return {
    channel_id: str(md.externalId),
    channel_name: str(md.title),
    channel_handle: handle(str(md.vanityChannelUrl)),
  };
}

function publish(): void {
  const videoId = currentVideoId();
  const data: YouTubeLive = { url: location.href };
  if (videoId) data.video = readVideo(videoId);
  else data.channel = readChannel();
  document.dispatchEvent(new CustomEvent("pc-yt-data", { detail: JSON.stringify(data) }));
}

document.addEventListener("pc-yt-request", publish);
for (const ev of ["yt-navigate-finish", "yt-page-data-updated", "yt-player-updated"]) {
  document.addEventListener(ev, () => setTimeout(publish, 0));
}
