import createClient, { type Middleware } from "openapi-fetch"
import type { paths } from "./schema"

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message)
  }
}

type Unauthorized = () => void
let onUnauthorized: Unauthorized = () => {}
export function setUnauthorizedHandler(fn: Unauthorized) {
  onUnauthorized = fn
}

const errors: Middleware = {
  async onResponse({ response, request }) {
    if (response.ok) return undefined
    let code = "http_" + response.status
    let message = response.statusText || "Request failed"
    try {
      const body = (await response.clone().json()) as { error?: { code: string; message: string } }
      if (body.error) ({ code, message } = body.error)
    } catch {
      /* not JSON */
    }
    if (response.status === 401 && !new URL(request.url).pathname.startsWith("/api/auth/")) onUnauthorized()
    throw new ApiError(response.status, code, message)
  },
}

export const api = createClient<paths>({ baseUrl: location.origin, credentials: "same-origin" })
api.use(errors)

/** Unwraps an openapi-fetch result; errors are thrown by the middleware. */
export async function data<T>(p: Promise<{ data?: T; error?: unknown }>): Promise<T> {
  const r = await p
  return r.data as T
}
