import type { APIRoute } from 'astro';
import { forward, isLiveSection, isValidRange, isValidTicker, json } from '../../../../data/liveProxy';

export const prerender = false;

export const GET: APIRoute = async ({ params, url }) => {
  const { ticker, section } = params;
  if (!isValidTicker(ticker)) return json(400, { error: 'Invalid ticker' });
  if (!isLiveSection(section)) return json(404, { error: `Unknown live section: ${section}` });

  let query = '';
  if (section === 'chart') {
    const range = url.searchParams.get('range') ?? '1y';
    if (!isValidRange(range)) return json(400, { error: `Invalid range: ${range}` });
    query = `?range=${range}`;
  }
  // fit fetches multi-year weekly history for every compared holding, so it needs a longer budget.
  const timeoutMs = section === 'fit' ? 95_000 : undefined;
  return forward(`/${section}/${encodeURIComponent(ticker.toUpperCase())}${query}`, timeoutMs);
};
