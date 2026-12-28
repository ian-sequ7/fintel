import type { APIRoute } from 'astro';
import { getReport, isUsingMockReport, parseTimestamp } from '../../data/report';
import secIndex from '../../../public/data/sec/_index.json';

// The refresh cron runs Mon-Fri only (14:30 and 21:00 UTC). Fri 21:00 -> Mon 14:30 is 65.5h,
// and a Monday market holiday stretches that to 89.5h, so 100h avoids false 503s on weekends
// while still flagging a pipeline that has been dead for a full trading week.
const MAX_AGE_HOURS = 100;

export const GET: APIRoute = async () => {
  const now = new Date();
  const timestamp = now.toISOString();

  try {
    const report = await getReport();

    const generatedAt = parseTimestamp(report.generatedAt);
    const ageHours = (now.getTime() - generatedAt.getTime()) / 3_600_000;

    let reason: string | undefined;
    if (isUsingMockReport()) {
      reason = 'report.json could not be loaded; serving mock data';
    } else if (Number.isNaN(ageHours)) {
      reason = `generatedAt is not a valid timestamp: ${report.generatedAt}`;
    } else if (ageHours > MAX_AGE_HOURS) {
      reason = `report is ${ageHours.toFixed(1)}h old (limit ${MAX_AGE_HOURS}h)`;
    }

    const dataCheck = {
      status: reason ? ('stale' as const) : ('ok' as const),
      ...(reason && { reason }),
      lastUpdated: report.generatedAt,
      ageHours: Number.isNaN(ageHours) ? null : Math.round(ageHours * 10) / 10,
      // SEC shards committed under public/data/sec (the per-ticker baseline), not Yahoo rows.
      stockCount: (secIndex as { count?: number }).count ?? 0,
    };

    const response = {
      status: reason ? ('unhealthy' as const) : ('ok' as const),
      timestamp,
      checks: {
        data: dataCheck,
      },
    };

    return new Response(JSON.stringify(response, null, 2), {
      status: reason ? 503 : 200,
      headers: { 'Content-Type': 'application/json' },
    });
  } catch (error) {
    const response = {
      status: 'error' as const,
      timestamp,
      checks: {
        data: {
          status: 'error' as const,
          message: error instanceof Error ? error.message : 'Unknown error',
        },
      },
    };

    return new Response(JSON.stringify(response, null, 2), {
      status: 503,
      headers: { 'Content-Type': 'application/json' },
    });
  }
};
