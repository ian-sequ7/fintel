import type { APIRoute } from 'astro';
import { forward } from '../../../data/liveProxy';

export const prerender = false;

/** Rule C market input: VTI % below its 52-week high, live from the sidecar (never committed). */
export const GET: APIRoute = () => forward('/marketdrawdown', 30_000);
