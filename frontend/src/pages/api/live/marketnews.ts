import type { APIRoute } from 'astro';
import { forward } from '../../../data/liveProxy';

export const prerender = false;

export const GET: APIRoute = () => forward('/marketnews', 30_000);
