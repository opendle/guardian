import { describe, expect, it } from "vitest"
import { guessMatcherKind, monogram, parseTarget, subjectTitle, subjectWhere, whereUrl } from "./subject"
import type { Subject } from "../api/types"

const yt: Subject = {
  key: "web:https://www.youtube.com/watch?v=x",
  kind: "web",
  label: "x",
  url: "https://www.youtube.com/watch?v=x",
  host: "www.youtube.com",
  title: "Egg drop from space - YouTube",
  youtube: { page: "watch", video_id: "x", channel_name: "Mark Rober" },
}

describe("subject display", () => {
  it("shows video title and channel", () => {
    expect(subjectTitle(yt)).toBe("Egg drop from space")
    expect(subjectWhere(yt)).toBe("Mark Rober")
  })
  it("shows host for pages and nothing for apps", () => {
    const page = { ...yt, youtube: null, title: "Khan", host: "www.khanacademy.org" }
    expect(subjectWhere(page)).toBe("khanacademy.org")
    expect(subjectWhere({ key: "app:a", kind: "app", label: "Pages", app_name: "Pages" })).toBeNull()
  })
  it("shows the open document of an app", () => {
    const app: Subject = {
      key: "app:p",
      kind: "app",
      label: "Preview",
      app_name: "Preview",
      window_title: "Lego.pdf",
    }
    expect(subjectWhere(app)).toBe("Lego.pdf")
    expect(subjectWhere({ ...app, window_title: "Preview" })).toBeNull()
    expect(whereUrl(app)).toBeNull()
  })
  it("links the channel and the site", () => {
    expect(whereUrl({ ...yt, youtube: { ...yt.youtube, channel_handle: "@MarkRober" } })).toBe(
      "https://www.youtube.com/@MarkRober",
    )
    expect(whereUrl({ ...yt, youtube: { ...yt.youtube, channel_id: "UCY1kMZp36IQSyNx_9h4mpCg" } })).toBe(
      "https://www.youtube.com/channel/UCY1kMZp36IQSyNx_9h4mpCg",
    )
    const page = { ...yt, youtube: null, url: "https://www.khanacademy.org/math/x?y=1" }
    expect(whereUrl(page)).toBe("https://www.khanacademy.org/")
  })
  it("shows a terminal command and its terminal", () => {
    const cli: Subject = {
      key: "app:com.googlecode.iterm2/claude",
      kind: "app",
      label: "Claude Code in iTerm2",
      bundle_id: "com.googlecode.iterm2",
      app_name: "iTerm2",
      process: "claude",
      process_name: "Claude Code",
    }
    expect(subjectTitle(cli)).toBe("Claude Code")
    expect(subjectWhere(cli)).toBe("iTerm2")
  })
  it("makes monograms", () => {
    expect(monogram("www.roblox.com")).toBe("R")
    expect(monogram("  éclair")).toBe("É")
  })
})

describe("preview target", () => {
  it("adds a scheme to domains", () => {
    expect(parseTarget("roblox.com", "web")).toMatchObject({ kind: "web", url: "https://roblox.com/" })
    expect(parseTarget("https://www.youtube.com/watch?v=1#t", "web")?.url).toBe(
      "https://www.youtube.com/watch?v=1",
    )
    expect(parseTarget("nodot", "web")).toBeNull()
    expect(parseTarget("com.mojang.minecraftlauncher", "app")).toMatchObject({ kind: "app" })
    expect(parseTarget("Claude", "app")).toMatchObject({ bundle_id: "com.apple.Terminal", process: "claude" })
  })
  it("guesses matcher kinds", () => {
    expect(guessMatcherKind("youtube.com")).toBe("domain")
    expect(guessMatcherKind("news.google.com")).toBe("domain")
    expect(guessMatcherKind("com.apple.Safari")).toBe("app")
    expect(guessMatcherKind("com.openai.*")).toBe("app")
    expect(guessMatcherKind("https://x.com/a")).toBe("url_prefix")
    expect(guessMatcherKind("https://x.com/*/a")).toBe("url_pattern")
    expect(guessMatcherKind("UCY1kMZp36IQSyNx_9h4mpCg")).toBe("youtube_channel")
    expect(guessMatcherKind("claude")).toBe("process")
  })
})
