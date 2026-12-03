// Page metadata extraction. Pure functions over a Document, so tests can run them on saved HTML.
import type { WebMeta, YouTubePage } from "../shared/protocol";

export interface PageInfo {
  url: string;
  title: string;
  description?: string;
  meta: WebMeta;
  /** false while site fields that the check needs are still missing (YouTube channel). */
  complete: boolean;
}

/** Data read in the page main world (src/content/youtube-main.ts). Fresh after SPA navigation. */
export interface YouTubeLive {
  url?: string;
  video?: {
    video_id?: string;
    channel_id?: string;
    channel_name?: string;
    channel_handle?: string;
    duration_seconds?: number;
    is_live?: boolean;
    title?: string;
  };
  channel?: { channel_id?: string; channel_name?: string; channel_handle?: string };
}

const MAX_DESCRIPTION = 500;

function metaContent(doc: Document, selector: string): string | undefined {
  const v = doc.querySelector(selector)?.getAttribute("content")?.trim();
  return v ? v : undefined;
}

export function extractGeneric(doc: Document, url: string): PageInfo {
  const named = Array.from(doc.querySelectorAll("meta[name]")).find(
    (m) => m.getAttribute("name")?.toLowerCase() === "description",
  );
  const description = named?.getAttribute("content")?.trim() || metaContent(doc, 'meta[property="og:description"]');
  const meta: WebMeta = { site: null };
  const lang = doc.documentElement.getAttribute("lang")?.trim();
  if (lang) meta.lang = lang;
  const ogType = metaContent(doc, 'meta[property="og:type"]');
  if (ogType) meta.og_type = ogType;
  const ogSite = metaContent(doc, 'meta[property="og:site_name"]');
  if (ogSite) meta.og_site_name = ogSite;
  const info: PageInfo = { url, title: doc.title.trim(), meta, complete: true };
  if (description) info.description = description.slice(0, MAX_DESCRIPTION);
  return info;
}

export function isYouTubeHost(host: string): boolean {
  return host === "www.youtube.com" || host === "youtube.com" || host === "m.youtube.com";
}

export function youTubePage(u: URL): { page: YouTubePage; videoId?: string } {
  const p = u.pathname;
  if (p === "/watch") {
    const v = u.searchParams.get("v");
    return v ? { page: "watch", videoId: v } : { page: "other" };
  }
  const shorts = /^\/shorts\/([^/?#]+)/.exec(p);
  if (shorts?.[1]) return { page: "shorts", videoId: shorts[1] };
  if (p === "/" || p === "") return { page: "home" };
  if (p === "/results") return { page: "search" };
  if (/^\/(@[^/]+|channel\/[^/]+|c\/[^/]+|user\/[^/]+)(\/.*)?$/.test(p)) return { page: "channel" };
  return { page: "other" };
}

/** ISO 8601 duration ("PT21M40S") to seconds. */
export function isoDurationSeconds(v: string | undefined): number | undefined {
  const m = v ? /^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$/.exec(v) : null;
  if (!m) return undefined;
  const [, d, h, min, s] = m.map((x) => (x ? parseInt(x, 10) : 0));
  return (d ?? 0) * 86400 + (h ?? 0) * 3600 + (min ?? 0) * 60 + (s ?? 0);
}

export function handleFromUrl(url: string | undefined): string | undefined {
  const m = url ? /\/(@[^/?#]+)/.exec(url) : null;
  return m?.[1] ? decodeURIComponent(m[1]) : undefined;
}

/** Reads a `var name = {...};` JSON object from the inline scripts of the first page load. */
function inlineJson(doc: Document, name: string): Record<string, unknown> | undefined {
  const marker = `var ${name} = `;
  for (const s of Array.from(doc.scripts)) {
    const text = s.textContent ?? "";
    const i = text.indexOf(marker);
    if (i < 0) continue;
    const start = i + marker.length;
    const end = jsonObjectEnd(text, start);
    if (end < 0) continue;
    try {
      return JSON.parse(text.slice(start, end)) as Record<string, unknown>;
    } catch {
      return undefined;
    }
  }
  return undefined;
}

function jsonObjectEnd(text: string, start: number): number {
  let depth = 0;
  let inString = false;
  for (let i = start; i < text.length; i++) {
    const c = text[i];
    if (inString) {
      if (c === "\\") i++;
      else if (c === '"') inString = false;
    } else if (c === '"') inString = true;
    else if (c === "{") depth++;
    else if (c === "}" && --depth === 0) return i + 1;
  }
  return -1;
}

type Obj = Record<string, unknown>;
const obj = (v: unknown): Obj | undefined => (v && typeof v === "object" ? (v as Obj) : undefined);
const str = (v: unknown): string | undefined => (typeof v === "string" && v ? v : undefined);

/** Video fields from the inline player response, only if it is for this video (YouTube keeps stale DOM after SPA navigation). */
function inlineVideo(doc: Document, videoId: string): YouTubeLive["video"] | undefined {
  const pr = inlineJson(doc, "ytInitialPlayerResponse");
  const vd = obj(pr?.videoDetails);
  if (!vd || vd.videoId !== videoId) return undefined;
  const mf = obj(obj(pr?.microformat)?.playerMicroformatRenderer);
  const live = obj(mf?.liveBroadcastDetails);
  const length = parseInt(str(vd.lengthSeconds) ?? "", 10);
  return {
    video_id: videoId,
    channel_id: str(vd.channelId) ?? str(mf?.externalChannelId),
    channel_name: str(vd.author) ?? str(mf?.ownerChannelName),
    channel_handle: handleFromUrl(str(mf?.ownerProfileUrl)),
    duration_seconds: Number.isFinite(length) ? length : undefined,
    is_live: vd.isLive === true || live?.isLiveNow === true,
  };
}

/** Video fields from the schema.org microformat, only if it is for this video. */
function microformatVideo(doc: Document, videoId: string): YouTubeLive["video"] | undefined {
  if (metaContent(doc, 'meta[itemprop="identifier"]') !== videoId) return undefined;
  const author = doc.querySelector('[itemprop="author"]');
  const name =
    author?.querySelector('[itemprop="name"]')?.getAttribute("content") ??
    doc.querySelector('link[itemprop="name"]')?.getAttribute("content") ??
    undefined;
  const authorUrl =
    author?.querySelector('[itemprop="url"]')?.getAttribute("href") ??
    Array.from(doc.querySelectorAll('link[itemprop="url"]'))
      .map((l) => l.getAttribute("href") ?? "")
      .find((h) => /\/(@|channel\/)/.test(h));
  return {
    video_id: videoId,
    channel_id: metaContent(doc, 'meta[itemprop="channelId"]'),
    channel_name: name ?? undefined,
    channel_handle: handleFromUrl(authorUrl),
    duration_seconds: isoDurationSeconds(metaContent(doc, 'meta[itemprop="duration"]')),
    is_live: metaContent(doc, 'meta[itemprop="isLiveBroadcast"]') === "True" ? true : undefined,
  };
}

function channelMatchesPath(path: string, c: { channel_id?: string; channel_handle?: string }): boolean {
  const seg = decodeURIComponent(path.split("/")[1] ?? "").toLowerCase();
  if (seg.startsWith("@")) return !!c.channel_handle && c.channel_handle.toLowerCase() === seg;
  if (seg === "channel") return path.split("/")[2] === c.channel_id;
  return true; // /c/ and /user/ URLs carry no stable key to compare.
}

function inlineChannel(doc: Document): YouTubeLive["channel"] | undefined {
  const md = obj(obj(obj(inlineJson(doc, "ytInitialData"))?.metadata)?.channelMetadataRenderer);
  if (!md) return undefined;
  return {
    channel_id: str(md.externalId),
    channel_name: str(md.title),
    channel_handle: handleFromUrl(str(md.vanityChannelUrl)),
  };
}

function defined<T extends object>(o: T): Partial<T> {
  return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== undefined && v !== "")) as Partial<T>;
}

export function extractYouTube(doc: Document, url: string, live?: YouTubeLive): PageInfo {
  const info = extractGeneric(doc, url);
  const u = new URL(url);
  const { page, videoId } = youTubePage(u);
  const meta: WebMeta = { ...info.meta, site: "youtube", page };
  // YouTube keeps the <meta> tags of the first loaded page after SPA navigation.
  delete meta.og_type;
  if (videoId) meta.og_type = "video.other";
  else if (page === "channel") meta.og_type = "profile";
  let complete = true;

  if (videoId) {
    const fromLive = live?.video?.video_id === videoId ? live.video : undefined;
    const v = {
      ...microformatVideo(doc, videoId),
      ...defined(inlineVideo(doc, videoId) ?? {}),
      ...defined(fromLive ?? {}),
    };
    Object.assign(meta, defined({ ...v, title: undefined }));
    meta.video_id = videoId;
    meta.is_short = page === "shorts";
    meta.is_live = v.is_live === true;
    // document.title changes some time after SPA navigation; the player title is current.
    if (fromLive?.title && !info.title.includes(fromLive.title)) info.title = `${fromLive.title} - YouTube`;
    // The DOM description belongs to the first loaded video after SPA navigation.
    if (metaContent(doc, 'meta[itemprop="identifier"]') !== videoId) delete info.description;
    complete = !!meta.channel_id;
  } else if (page === "channel") {
    const candidates = [live?.channel, inlineChannel(doc)].filter(
      (c): c is NonNullable<YouTubeLive["channel"]> => !!c && channelMatchesPath(u.pathname, c),
    );
    const c = candidates[0];
    if (c) Object.assign(meta, defined(c));
    if (!meta.channel_handle) {
      const h = handleFromUrl(u.pathname);
      if (h) meta.channel_handle = h;
    }
    complete = !!meta.channel_id;
  }
  info.meta = meta;
  info.complete = complete;
  return info;
}

export function extractPage(doc: Document, url: string, live?: YouTubeLive): PageInfo {
  try {
    if (isYouTubeHost(new URL(url).hostname)) return extractYouTube(doc, url, live);
  } catch {
    // Fall through to generic.
  }
  return extractGeneric(doc, url);
}
