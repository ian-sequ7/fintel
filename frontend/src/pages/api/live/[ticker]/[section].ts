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
  return forward(`/${section}/${encodeURIComponent(ticker.toUpperCase())}${query}`);
};
