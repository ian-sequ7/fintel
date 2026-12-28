import type { APIRoute } from "astro";
import { getUniverse } from "../../data/report";

export const prerender = true;

/** [ticker, company name] pairs for the global ticker jump box, from the committed universe. */
export const GET: APIRoute = () => {
  const rows = getUniverse().map((u) => [u.ticker, (u.name ?? u.ticker).replace(/&amp;/g, "&")]);
  return new Response(JSON.stringify(rows), {
    headers: { "Content-Type": "application/json", "Cache-Control": "public, max-age=3600" },
  });
};
