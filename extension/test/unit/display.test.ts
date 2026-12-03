import { describe, expect, it } from "vitest";
import { displayHost, displayTitle } from "../../src/shared/display";
import type { WebSubject } from "../../src/shared/protocol";

const s = (title: string, meta: WebSubject["meta"]): WebSubject => ({
  kind: "web",
  url: "https://x.test/",
  title,
  meta,
});

describe("display", () => {
  it("drops the site name after the title", () => {
    expect(displayTitle(s("Squirrel Maze - YouTube", { site: "youtube" }))).toBe("Squirrel Maze");
    expect(displayTitle(s("Roblox | Roblox", { site: null, og_site_name: "Roblox" }))).toBe("Roblox");
    expect(displayTitle(s("YouTube", { site: "youtube" }))).toBe("YouTube");
    expect(displayTitle(s("A - B", { site: null }))).toBe("A - B");
  });
  it("shows the host without www", () => {
    expect(displayHost("https://www.youtube.com/watch?v=1")).toBe("youtube.com");
    expect(displayHost("chrome://settings/")).toBe("settings");
  });
});
