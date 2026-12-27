import type { APIRoute } from "astro";
import { getAllStocks } from "../../data/report";

export const prerender = true;

/** [ticker, company name] pairs for the global ticker jump box. */
export const GET: APIRoute = () => {
  const rows = getAllStocks().map((s) => [s.ticker, s.companyName.replace(/&amp;/g, "&")]);
  return new Response(JSON.stringify(rows), {
    headers: { "Content-Type": "application/json", "Cache-Control": "public, max-age=3600" },
  });
};
