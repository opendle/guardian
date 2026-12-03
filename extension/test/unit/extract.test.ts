// @vitest-environment happy-dom
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { extractPage, isoDurationSeconds, youTubePage } from "../../src/content/extract";

function load(name: string): Document {
  const html = readFileSync(join(import.meta.dirname, "../fixtures", name), "utf8");
  return new DOMParser().parseFromString(html, "text/html");
}

describe("generic page", () => {
  it("reads title, description and OpenGraph", () => {
    const info = extractPage(load("generic.html"), "https://www.lego.com/fr-fr/product/42143");
    expect(info).toEqual({
      url: "https://www.lego.com/fr-fr/product/42143",
      title: "Lego Technic 42143 Ferrari Daytona SP3",
      description: "Build the iconic supercar.",
      meta: { site: null, lang: "fr", og_type: "product", og_site_name: "LEGO.com" },
      complete: true,
    });
  });

  it("caps the description at 500 chars", () => {
    const doc = load("generic.html");
    doc.querySelector('meta[name="Description"]')?.setAttribute("content", "x".repeat(900));
    expect(extractPage(doc, "https://a.test/").description).toHaveLength(500);
  });
});

describe("YouTube", () => {
  it("reads a watch page on first load", () => {
    const info = extractPage(load("youtube-watch.html"), "https://www.youtube.com/watch?v=hFZFjoX2cGg&t=3s");
    expect(info.title).toBe("Backyard Squirrel Maze 1.0- Ninja Warrior Course - YouTube");
    expect(info.description).toMatch(/^Squirrels were stealing/);
    expect(info.complete).toBe(true);
    expect(info.meta).toEqual({
      site: "youtube",
      lang: "en",
      og_type: "video.other",
      og_site_name: "YouTube",
      page: "watch",
      video_id: "hFZFjoX2cGg",
      channel_id: "UCY1kMZp36IQSyNx_9h4mpCg",
      channel_name: "Mark Rober",
      channel_handle: "@MarkRober",
      duration_seconds: 1220,
      is_short: false,
      is_live: false,
    });
  });

  it("marks shorts", () => {
    const info = extractPage(load("youtube-shorts.html"), "https://www.youtube.com/shorts/1wkPMUZ9vX4");
    expect(info.meta).toMatchObject({
      page: "shorts",
      video_id: "1wkPMUZ9vX4",
      is_short: true,
      channel_id: "UCwmZiChSryoWQCZMIQezgTg",
      channel_name: "BBC Earth",
      channel_handle: "@bbcearth",
    });
    expect(info.complete).toBe(true);
  });

  it("ignores stale page data after SPA navigation", () => {
    const info = extractPage(load("youtube-watch.html"), "https://www.youtube.com/watch?v=OTHER123456");
    expect(info.meta.video_id).toBe("OTHER123456");
    expect(info.meta.channel_id).toBeUndefined();
    expect(info.description).toBeUndefined();
    expect(info.complete).toBe(false);
  });

  it("uses live player data after SPA navigation", () => {
    const info = extractPage(load("youtube-watch.html"), "https://www.youtube.com/watch?v=OTHER123456", {
      video: {
        video_id: "OTHER123456",
        channel_id: "UCX6OQ3DkcsbYNE6H8uQQuVA",
        channel_name: "MrBeast",
        channel_handle: "@MrBeast",
        duration_seconds: 900,
        is_live: false,
        title: "Last To Leave",
      },
    });
    expect(info.title).toBe("Last To Leave - YouTube");
    expect(info.meta).toMatchObject({
      video_id: "OTHER123456",
      channel_id: "UCX6OQ3DkcsbYNE6H8uQQuVA",
      channel_name: "MrBeast",
      channel_handle: "@MrBeast",
      duration_seconds: 900,
      is_live: false,
    });
    expect(info.complete).toBe(true);
  });

  it("ignores live data for another video", () => {
    const info = extractPage(load("youtube-watch.html"), "https://www.youtube.com/watch?v=hFZFjoX2cGg", {
      video: { video_id: "zzz", channel_id: "UCwrong" },
    });
    expect(info.meta.channel_id).toBe("UCY1kMZp36IQSyNx_9h4mpCg");
  });

  it("reads a channel page", () => {
    const info = extractPage(load("youtube-channel.html"), "https://www.youtube.com/@MarkRober");
    expect(info.meta).toMatchObject({
      site: "youtube",
      page: "channel",
      channel_id: "UCY1kMZp36IQSyNx_9h4mpCg",
      channel_name: "Mark Rober",
      channel_handle: "@MarkRober",
    });
    expect(info.complete).toBe(true);
  });

  it("does not use channel data of another channel", () => {
    const info = extractPage(load("youtube-channel.html"), "https://www.youtube.com/@MrBeast/videos");
    expect(info.meta.channel_id).toBeUndefined();
    expect(info.meta.channel_handle).toBe("@MrBeast");
    expect(info.complete).toBe(false);
  });

  it("classifies pages", () => {
    const p = (u: string) => youTubePage(new URL(u)).page;
    expect(p("https://www.youtube.com/")).toBe("home");
    expect(p("https://www.youtube.com/results?search_query=x")).toBe("search");
    expect(p("https://www.youtube.com/channel/UC123/videos")).toBe("channel");
    expect(p("https://www.youtube.com/feed/subscriptions")).toBe("other");
    expect(p("https://www.youtube.com/watch")).toBe("other");
  });

  it("parses ISO durations", () => {
    expect(isoDurationSeconds("PT21M40S")).toBe(1300);
    expect(isoDurationSeconds("PT1H2M3S")).toBe(3723);
    expect(isoDurationSeconds("P0D")).toBe(0);
    expect(isoDurationSeconds("nope")).toBeUndefined();
  });
});
