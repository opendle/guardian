import { expect, it } from "vitest"
import { planClick } from "./pushAction"
import type { PushPayload } from "../api/types"

const p: PushPayload = {
  type: "access_request",
  title: "Leo asks",
  body: "roblox.com",
  url: "/requests/r1",
  tag: "request-r1",
  request_id: "r1",
  actions: [{ action: "approve:30", title: "30 min" }],
}

it("maps notification actions to request endpoints", () => {
  expect(planClick(p, "approve:30")).toEqual({
    call: { path: "/api/requests/r1/approve", body: { minutes: 30 } },
    fallback: "/requests/r1",
  })
  expect(planClick(p, "deny")).toEqual({ call: { path: "/api/requests/r1/deny" }, fallback: "/requests/r1" })
  expect(planClick(p, "")).toEqual({ open: "/requests/r1" })
  expect(planClick(p, "approve:x")).toEqual({ open: "/requests/r1" })
  expect(planClick({ ...p, type: "device_alert", url: "/devices/d1", request_id: null }, "deny")).toEqual({
    open: "/devices/d1",
  })
})
