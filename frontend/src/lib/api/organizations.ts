import { api } from "./client";
import type { Organization } from "@/lib/types/api";

export const organizationsApi = {
  me(): Promise<Organization> {
    return api.get<Organization>("/api/organizations/me");
  },
  update(payload: Partial<Pick<Organization, "name">>): Promise<Organization> {
    return api.patch<Organization>("/api/organizations/me", payload);
  },
};
