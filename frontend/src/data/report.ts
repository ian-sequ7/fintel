/**
 * Data loading utilities for the financial dashboard.
 * Provides functions to load and query report data.
 */

import type { PolicyScreen,
  FinancialReport,
  StockPick,
  StockDetail,
  LiteStock,
  MacroIndicator,
  MacroContext,
  NewsItem,
  Timeframe,
  SortOption,
  NewsCategory,
  Sector,
  PricePoint,
  SmartMoneySignal,
  SmartMoneyContext,
  SmartMoneySignalType,
  HedgeFundDetails,
  DailyBriefing,
  SmartMoneyV2,
} from "./types";
import universeData from "./universe.json";

// =============================================================================
// Data Loading
// =============================================================================

let _cachedReport: FinancialReport | null = null;
let _usingMock = false;

/** True when report.json could not be loaded and mock data is being served. */
export function isUsingMockReport(): boolean {
  return _usingMock;
}

const _HAS_TZ = /(Z|[+-]\d{2}:?\d{2})$/i;

/**
 * Parse a report timestamp. ISO date-times without a timezone suffix are
 * treated as UTC (the backend wrote naive UTC); JS would otherwise read them as local.
 */
export function parseTimestamp(value: string): Date {
  const isDateTime = /T\d{2}:\d{2}/.test(value);
  return new Date(isDateTime && !_HAS_TZ.test(value) ? `${value}Z` : value);
}

/**
 * Load the financial report data.
 * Caches the result for subsequent calls.
 */
export async function getReport(): Promise<FinancialReport> {
  if (_cachedReport) {
    return _cachedReport;
  }

  try {
    const data = await import("./report.json");
    _cachedReport = data.default as FinancialReport;
    return _cachedReport;
  } catch (error) {
    console.warn("Failed to load report.json, using mock data:", error);
    _usingMock = true;
    _cachedReport = _generateMockReport();
    return _cachedReport;
  }
}

/**
 * Synchronous version for Astro components.
 * Must be called after getReport() or will return mock data.
 */
export function getReportSync(): FinancialReport {
  if (_cachedReport) {
    return _cachedReport;
  }
  // Return mock data if not loaded
  _usingMock = true;
  _cachedReport = _generateMockReport();
  return _cachedReport;
}

// Initialize cache at module load (for static builds)
try {
  const data = await import("./report.json");
  _cachedReport = data.default as FinancialReport;
} catch {
  // Will use mock data
}

// =============================================================================
// Stock Picks
// =============================================================================

// =============================================================================
// Stock Details
// =============================================================================

export interface UniverseEntry {
  ticker: string;
  name: string | null;
  exchange: string | null;
  indices: string[];
  foreign: boolean;
  /** Wikipedia GICS bucket for index names; null for the rest. */
  sector?: string | null;
}

/**
 * The weekly universe (US-listed >= $10B plus index members), exported from config/universe.json
 * by orchestration/universe_builder.py. Tickers and names only: prices come from the live quote.
 */
export function getUniverse(): UniverseEntry[] {
  return (universeData as { tickers?: UniverseEntry[] }).tickers ?? [];
}

// =============================================================================
// Macro Data
// =============================================================================

/**
 * Get all macro data (indicators and risks).
 */
export function getPolicyScreen(): PolicyScreen | undefined {
  return getReportSync().policyScreen;
}

export function getSmartMoneyV2(): SmartMoneyV2 | undefined {
  return getReportSync().smartMoneyV2;
}

/** "2026-09-30" -> "Q3 2026" (calendar quarter of the period end date). */
export function quarterLabel(period: string): string {
  const m = /^(\d{4})-(\d{2})/.exec(period);
  if (!m) return period;
  return `Q${Math.ceil(Number(m[2]) / 3)} ${m[1]}`;
}

export function getMacroData(): MacroContext {
  const report = getReportSync();
  return report.macro;
}

// =============================================================================
// Daily Briefing
// =============================================================================

// =============================================================================
// News
// =============================================================================

// =============================================================================
// Smart Money
// =============================================================================

// =============================================================================
// Summary & Stats
// =============================================================================

/**
 * Get the report generation timestamp.
 */
export function getGeneratedAt(): Date {
  const report = getReportSync();
  return parseTimestamp(report.generatedAt);
}

// =============================================================================
// Formatting Utilities
// =============================================================================

/**
 * Format relative time from ISO date string.
 */
export function formatRelativeTime(isoDate: string): string {
  const date = parseTimestamp(isoDate);
  const now = new Date();
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffMins < 1) return "just now";
  if (diffMins < 60) return `${diffMins}m ago`;
  if (diffHours < 24) return `${diffHours}h ago`;
  if (diffDays < 7) return `${diffDays}d ago`;

  return date.toLocaleDateString();
}

/**
 * Format price change with sign.
 */
export function formatChange(change: number, isPercent = false): string {
  const sign = change >= 0 ? "+" : "";
  const suffix = isPercent ? "%" : "";
  return `${sign}${change.toFixed(2)}${suffix}`;
}

// =============================================================================
// Mock Data Generator
// =============================================================================

function _generatePriceHistory(
  basePrice: number,
  days: number = 30
): PricePoint[] {
  const history: PricePoint[] = [];
  let price = basePrice * 0.95; // Start 5% lower
  const today = new Date();

  for (let i = days; i >= 0; i--) {
    const date = new Date(today);
    date.setDate(date.getDate() - i);

    // Skip weekends
    if (date.getDay() === 0 || date.getDay() === 6) continue;

    const volatility = 0.02;
    const drift = 0.001; // Slight upward bias
    const change = (Math.random() - 0.48 + drift) * volatility * price;

    const open = price;
    const close = price + change;
    const high = Math.max(open, close) * (1 + Math.random() * 0.01);
    const low = Math.min(open, close) * (1 - Math.random() * 0.01);

    history.push({
      time: date.toISOString().split("T")[0],
      open: Number(open.toFixed(2)),
      high: Number(high.toFixed(2)),
      low: Number(low.toFixed(2)),
      close: Number(close.toFixed(2)),
      volume: Math.floor(Math.random() * 50000000) + 10000000,
    });

    price = close;
  }

  return history;
}

function _generateMockReport(): FinancialReport {
  return {
    generatedAt: new Date().toISOString(),
    version: "mock",
    macro: { indicators: [], lastUpdated: new Date().toISOString() },
  };
}

/** The committed report is daily; there are no committed prices, so freshness is the report time. */
export function getPricesUpdatedAt(): Date {
  return getGeneratedAt();
}
