import type { APIRoute } from 'astro';
import { forward } from '../../../data/liveProxy';

export const prerender = false;

// Cheap probe for the header status dot: short timeout, no upstream calls.
export const GET: APIRoute = () => forward('/health', 2_000);
