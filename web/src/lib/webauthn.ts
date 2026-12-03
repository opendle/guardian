import { startAuthentication, startRegistration } from "@simplewebauthn/browser"
import { api, data } from "../api/client"
import type { Me } from "../api/types"

type Options = Parameters<typeof startRegistration>[0]["optionsJSON"]
type AuthOptions = Parameters<typeof startAuthentication>[0]["optionsJSON"]

export async function signIn(): Promise<Me> {
  const o = await data(api.POST("/api/auth/login/options"))
  const credential = await startAuthentication({ optionsJSON: o.options as unknown as AuthOptions })
  return data(
    api.POST("/api/auth/login/verify", {
      body: { flow_id: o.flow_id, credential: credential as unknown as Record<string, unknown> },
    }),
  )
}

export async function register(token: string): Promise<Me> {
  const o = await data(api.POST("/api/auth/register/options", { body: { token } }))
  const credential = await startRegistration({ optionsJSON: o.options as unknown as Options })
  return data(
    api.POST("/api/auth/register/verify", {
      body: { flow_id: o.flow_id, credential: credential as unknown as Record<string, unknown> },
    }),
  )
}

export async function addPasskey(): Promise<Me> {
  const o = await data(api.POST("/api/auth/passkeys/options"))
  const credential = await startRegistration({ optionsJSON: o.options as unknown as Options })
  return data(
    api.POST("/api/auth/passkeys/verify", {
      body: { flow_id: o.flow_id, credential: credential as unknown as Record<string, unknown> },
    }),
  )
}

/** User closed the system sheet: not an error to show. */
export function isCancel(e: unknown): boolean {
  const name = (e as { name?: string })?.name
  return name === "NotAllowedError" || name === "AbortError"
}
