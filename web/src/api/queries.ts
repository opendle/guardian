import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query"
import { api, data, ApiError } from "./client"
import type { Group, PolicyIn, SettingsPatch } from "./types"

export const keys = {
  me: ["me"] as const,
  kids: ["kids"] as const,
  kid: (id: string) => ["kids", id] as const,
  devices: (kid?: string) => ["devices", kid ?? "all"] as const,
  device: (id: string) => ["device", id] as const,
  groups: ["groups"] as const,
  settings: ["settings"] as const,
  requests: (status: string) => ["requests", status] as const,
  request: (id: string) => ["request", id] as const,
  adults: ["adults"] as const,
  timeline: (kid: string, date: string) => ["timeline", kid, date] as const,
  stats: (kid: string, from: string, to: string) => ["stats", kid, from, to] as const,
  unknown: ["unknown"] as const,
  grants: (kid: string) => ["grants", kid] as const,
  challenges: ["challenges"] as const,
}

export function useMe() {
  return useQuery({
    queryKey: keys.me,
    queryFn: async () => {
      try {
        return await data(api.GET("/api/auth/me"))
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) return null
        throw e
      }
    },
    staleTime: 5 * 60_000,
  })
}

export const useKids = () => useQuery({ queryKey: keys.kids, queryFn: () => data(api.GET("/api/kids")) })

export const useKid = (id: string) =>
  useQuery({
    queryKey: keys.kid(id),
    queryFn: () => data(api.GET("/api/kids/{kid_id}", { params: { path: { kid_id: id } } })),
  })

export const useDevices = (kid?: string, enabled = true) =>
  useQuery({
    queryKey: keys.devices(kid),
    enabled,
    queryFn: () => data(api.GET("/api/devices", { params: { query: kid ? { kid_id: kid } : {} } })),
    refetchInterval: 30_000,
  })

export const useGroups = () =>
  useQuery({ queryKey: keys.groups, queryFn: () => data(api.GET("/api/groups")) })

export const useSettings = () =>
  useQuery({ queryKey: keys.settings, queryFn: () => data(api.GET("/api/settings")), staleTime: 60_000 })

export const useRequests = (status: "pending" | "all") =>
  useQuery({
    queryKey: keys.requests(status),
    queryFn: () =>
      data(
        api.GET("/api/requests", {
          params: { query: status === "pending" ? { status: "pending" } : { limit: 40 } },
        }),
      ),
    refetchInterval: status === "pending" ? 60_000 : false,
  })

export const useAdults = () =>
  useQuery({ queryKey: keys.adults, queryFn: () => data(api.GET("/api/adults")) })

export function useSettingsMutation() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: SettingsPatch) => data(api.PATCH("/api/settings", { body })),
    onSuccess: (s) => qc.setQueryData(keys.settings, s),
  })
}

export function setGroup(qc: QueryClient, g: Group) {
  qc.setQueryData<Group[]>(keys.groups, (xs) =>
    xs ? (xs.some((x) => x.id === g.id) ? xs.map((x) => (x.id === g.id ? g : x)) : [...xs, g]) : xs,
  )
}

export async function savePolicy(policyId: string | null, groupId: string, body: PolicyIn) {
  return policyId
    ? data(api.PUT("/api/policies/{policy_id}", { params: { path: { policy_id: policyId } }, body }))
    : data(api.POST("/api/groups/{group_id}/policies", { params: { path: { group_id: groupId } }, body }))
}

export function invalidateActivity(qc: QueryClient) {
  void qc.invalidateQueries({ queryKey: ["requests"] })
  void qc.invalidateQueries({ queryKey: ["timeline"] })
  void qc.invalidateQueries({ queryKey: keys.challenges })
}
