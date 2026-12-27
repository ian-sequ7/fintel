import type { APIRoute } from 'astro';
import { forward } from '../../../data/liveProxy';

export const prerender = false;

// Batch download of ~500 tickers can take a while on a cold cache.
export const GET: APIRoute = () => forward('/heatmap', 90_000);
