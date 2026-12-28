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
  MacroRisk,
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

/**
 * Get macro indicators.
 */
export function getMacroIndicators(): MacroIndicator[] {
  return getMacroData().indicators;
}

/**
 * Get macro risks, optionally filtered by severity.
 */
export function getMacroRisks(severity?: "low" | "medium" | "high"): MacroRisk[] {
  const risks = getMacroData().risks;
  if (!severity) {
    return risks;
  }
  return risks.filter((risk) => risk.severity === severity);
}

// =============================================================================
// Daily Briefing
// =============================================================================

/**
 * Format time remaining until an event.
 */
export function formatTimeUntil(isoDateTime: string): string {
  const eventTime = new Date(isoDateTime);
  const now = new Date();
  const diffMs = eventTime.getTime() - now.getTime();

  if (diffMs < 0) return "Now";

  const diffMins = Math.floor(diffMs / 60000);
  const diffHours = Math.floor(diffMs / 3600000);
  const diffDays = Math.floor(diffMs / 86400000);

  if (diffDays > 0) {
    const remainingHours = diffHours % 24;
    return `${diffDays}d ${remainingHours}h`;
  }
  if (diffHours > 0) {
    const remainingMins = diffMins % 60;
    return `${diffHours}h ${remainingMins}m`;
  }
  return `${diffMins}m`;
}

/**
 * Format event time for display in user's local timezone.
 */
export function formatEventTime(isoDateTime: string): string {
  const date = new Date(isoDateTime);
  return date.toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  });
}

/**
 * Format percentage with sign.
 * Note: Backtest values are already in percentage form (e.g., 7.61 means 7.61%, not 0.0761).
 */
export function formatPercent(value: number, decimals: number = 1): string {
  const sign = value >= 0 ? "+" : "";
  return `${sign}${value.toFixed(decimals)}%`;
}

// =============================================================================
// News
// =============================================================================

// =============================================================================
// Smart Money
// =============================================================================

/**
 * Format smart money signal strength as percentage.
 */
export function formatSignalStrength(strength: number): string {
  return `${Math.round(strength * 100)}%`;
}

/**
 * Get signal strength level.
 */
export function getSignalStrengthLevel(strength: number): "strong" | "moderate" | "weak" {
  if (strength >= 0.7) return "strong";
  if (strength >= 0.4) return "moderate";
  return "weak";
}

/**
 * Format shares for display.
 */
export function formatShares(shares: number): string {
  if (shares >= 1e9) return `${(shares / 1e9).toFixed(2)}B`;
  if (shares >= 1e6) return `${(shares / 1e6).toFixed(2)}M`;
  if (shares >= 1e3) return `${(shares / 1e3).toFixed(1)}K`;
  return shares.toLocaleString();
}

/**
 * Format hedge fund action for display.
 */
export function formatHedgeFundAction(action: string): { label: string; color: string; icon: string } {
  switch (action) {
    case "new":
      return { label: "New Position", color: "text-success", icon: "🆕" };
    case "increased":
      return { label: "Increased", color: "text-success", icon: "📈" };
    case "decreased":
      return { label: "Decreased", color: "text-danger", icon: "📉" };
    case "sold":
      return { label: "Sold", color: "text-danger", icon: "🚫" };
    default:
      return { label: "Unchanged", color: "text-text-secondary", icon: "➡️" };
  }
}

/**
 * Format amount range for congress trades.
 */
export function formatAmountRange(low: number, high: number): string {
  const formatAmount = (n: number) => {
    if (n >= 1e6) return `$${(n / 1e6).toFixed(1)}M`;
    if (n >= 1e3) return `$${(n / 1e3).toFixed(0)}K`;
    return `$${n}`;
  };
  return `${formatAmount(low)} - ${formatAmount(high)}`;
}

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
 * Format conviction score as percentage.
 */
export function formatConviction(score: number): string {
  return `${Math.round(score * 100)}%`;
}

/**
 * Get conviction level label.
 */
export function getConvictionLevel(score: number): "high" | "medium" | "low" {
  if (score >= 0.7) return "high";
  if (score >= 0.4) return "medium";
  return "low";
}

/**
 * Format price change with sign.
 */
export function formatChange(change: number, isPercent = false): string {
  const sign = change >= 0 ? "+" : "";
  const suffix = isPercent ? "%" : "";
  return `${sign}${change.toFixed(2)}${suffix}`;
}

/**
 * Format large numbers (market cap, volume).
 */
export function formatLargeNumber(num: number | null | undefined): string {
  if (num === null || num === undefined) return "-";
  if (num >= 1e12) return `$${(num / 1e12).toFixed(2)}T`;
  if (num >= 1e9) return `$${(num / 1e9).toFixed(2)}B`;
  if (num >= 1e6) return `$${(num / 1e6).toFixed(2)}M`;
  if (num >= 1e3) return `$${(num / 1e3).toFixed(2)}K`;
  return `$${num.toFixed(2)}`;
}

/**
 * Format price.
 */
export function formatPrice(price: number | null | undefined): string {
  if (price === null || price === undefined) return "-";
  return `$${price.toFixed(2)}`;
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
    macro: { indicators: [], risks: [], lastUpdated: new Date().toISOString() },
  };
}

/** The committed report is daily; there are no committed prices, so freshness is the report time. */
export function getPricesUpdatedAt(): Date {
  return getGeneratedAt();
}
