import { redirect } from "next/navigation";

/**
 * Fleet -> Without agent is part of Fleet -> Discovered now (one list of every discovery method). Old links and
 * bookmarks land there with the same source and search filter.
 */
export default async function WithoutAgentPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = await searchParams;
  const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) || "";
  const target = new URLSearchParams();
  for (const key of ["source", "search", "os", "ou"]) if (one(params[key])) target.set(key, one(params[key]));
  redirect(`/discovered${target.size ? `?${target}` : ""}`);
}
