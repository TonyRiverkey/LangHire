import { request } from "./api";

export interface EmployerAccount {
  id: string;
  employer: string;
  origin: string;
  scope: string;
  url: string;
  email: string;
  username?: string;
  job_urls: string[];
  sender_domains: string[];
  status: "setup_required" | "ready" | "verification_required" | "needs_attention";
  created_at: string;
}

export const getEmployerAccounts = () => request<{ accounts: EmployerAccount[]; secure_storage?: boolean;
  storage_backend?: "keychain" | "unavailable" }>("/employer-accounts");
export const prepareEmployerAccount = (body: { job_url: string; url: string; email: string; password?: string; sender_domains: string[] }) =>
  request<EmployerAccount>("/employer-accounts", { method: "POST", body: JSON.stringify(body) });
export const copyEmployerPassword = (id: string) =>
  request<{ success: boolean; message: string }>(`/employer-accounts/${id}/copy-password`, { method: "POST" });
export const markEmployerReady = (id: string) =>
  request<EmployerAccount>(`/employer-accounts/${id}/status`, { method: "PUT", body: JSON.stringify({ status: "ready" }) });
export const saveVerificationSenders = (id: string, domains: string[]) =>
  request<EmployerAccount>(`/employer-accounts/${id}/verification-senders`, { method: "PUT", body: JSON.stringify({ sender_domains: domains }) });
