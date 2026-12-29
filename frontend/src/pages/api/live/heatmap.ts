import type { APIRoute } from 'astro';
import { forward } from '../../../data/liveProxy';

export const prerender = false;

// The sidecar answers within ~10s (data, stale data, or a `warming` marker the client polls).
export const GET: APIRoute = () => forward('/heatmap', 20_000);
