/**
 * TypeScript types for financial dashboard data.
 * Comprehensive type definitions for the fintel frontend.
 */

// =============================================================================
// Core Types
// =============================================================================

export type Timeframe = "short" | "medium" | "long";
export type Severity = "low" | "medium" | "high";
export type Trend = "up" | "down" | "flat";
export type NewsCategory = "market" | "company" | "macro" | "earnings";
export type SortOption = "conviction" | "ticker" | "price" | "change";
export type Sector =
  | "technology"
  | "healthcare"
  | "finance"
  | "consumer"
  | "energy"
  | "industrials"
  | "materials"
  | "utilities"
  | "real_estate"
  | "communications";

// =============================================================================
// Price Data
// =============================================================================

export interface PricePoint {
  time: string; // YYYY-MM-DD format for lightweight-charts
  open: number;
  high: number;
  low: number;
  close: number;
  volume?: number;
}

/**
 * Pre-computed technical indicators from server.
 * Avoids duplicating indicator logic in TypeScript.
 */
export interface PrecomputedIndicators {
  rsi: (number | null)[];
  macdLine: (number | null)[];
  macdSignal: (number | null)[];
  macdHistogram: (number | null)[];
  bbUpper: (number | null)[];
  bbMiddle: (number | null)[];
  bbLower: (number | null)[];
  sma50: (number | null)[];
  sma200: (number | null)[];
}

// =============================================================================
// Stock Types
// =============================================================================

export interface StockPick {
  ticker: string;
  companyName: string;
  currentPrice: number;
  priceChange: number;
  priceChangePercent: number;
  convictionScore: number; // 0-1
  timeframe: Timeframe;
  thesis: string;
  riskFactors: string[];
  sector: Sector;
  entryPrice?: number | null;
  targetPrice?: number | null;
  stopLoss?: number | null;
  marketCap?: number;
  peRatio?: number;
  volume?: number;
  indices?: IndexMembership[]; // Which indices this stock belongs to
}

export interface StockDetail extends StockPick {
  priceHistory: PricePoint[];
  relatedNews: NewsItem[];
  fundamentals: StockFundamentals;
  indicators?: PrecomputedIndicators; // Server-computed indicators (avoids TS duplication)
}

export interface StockFundamentals {
  peTrailing?: number;
  peForward?: number;
  pegRatio?: number | null;
  priceToBook?: number | null;
  revenueGrowth?: number;
  profitMargin?: number;
  dividendYield?: number | null;
  beta?: number | null;
  fiftyTwoWeekHigh?: number;
  fiftyTwoWeekLow?: number;
  avgVolume?: number;
}

/**
 * Index membership - which major US indices the stock belongs to.
 */
export type IndexMembership = "S&P 500" | "Dow 30" | "NASDAQ-100";

/**
 * Full stock data with price info, chart history, and fundamentals.
 * Includes S&P 500 + Dow 30 + NASDAQ-100 stocks.
 * All stocks now get full fundamentals for Key Metrics display.
 */
export interface LiteStock {
  ticker: string;
  companyName: string;
  sector: Sector | string;
  currentPrice: number;
  priceChange: number;
  priceChangePercent: number;
  volume?: number;
  marketCap?: number;
  indices?: IndexMembership[]; // Which indices this stock belongs to
  priceHistory?: PricePoint[]; // 90 days of OHLCV data for charts
  fundamentals?: StockFundamentals; // Full fundamentals for Key Metrics
}

// =============================================================================
// Macro Types
// =============================================================================

/** Direction of the 3-month change ("none" = no reference observation). */
export type Direction3m = "up" | "down" | "flat" | "none";

/** One FRED series with facts computed from its own history. No scores, no sector tags. */
export interface MacroIndicator {
  id: string; // FRED series id (FEDTARGET = synthetic Fed target range row)
  name: string;
  unit: string;
  value: number;
  display?: string; // e.g. "4.00–4.25" when a single number is not enough
  date: string; // observation date, YYYY-MM-DD
  change3m: number | null; // in the unit shown (pp for rates/YoY)
  change3mPct?: number | null; // % change, for level series
  direction: Direction3m;
  percentile10y: number | null; // 0-100 within up to 10y of its own history
  percentileYears?: number; // years of history actually used
  /** alarm/watch only when a rule C threshold (config/macro_rules.toml) is on; else context */
  status: "alarm" | "watch" | "context";
  note: string;
  lastMove?: { date: string; from: number; to: number } | null;
  source: string;
  sourceUrl: string;
}

export interface MacroAlarmSignal {
  key: string;
  name: string;
  value: number | null;
  threshold: string;
  fired: boolean;
  as_of: string | null;
  note?: string;
}

/** Macro alarm ("rule C"). Info only: a fired rule means "do a written review", never a trade. */
export interface MacroAlarm {
  status: "OK" | "WATCH" | "REVIEW" | "INCOMPLETE" | "UNKNOWN";
  rule_c_fired: boolean;
  core_fired?: number;
  core_needed?: number;
  signals: MacroAlarmSignal[];
  warnings: MacroAlarmSignal[];
  missing: string[];
  stale?: string[];
  reason?: string;
  errors?: string[];
  generatedAt: string;
}

export interface MacroContext {
  indicators: MacroIndicator[];
  lastUpdated: string;
  ruleC?: MacroAlarm;
}

// =============================================================================
// News Types
// =============================================================================

export interface NewsItem {
  id: string;
  headline: string;
  source: string;
  url: string;
  publishedAt: string; // ISO date string
  category: NewsCategory;
  relevanceScore: number; // 0-1
  tickersMentioned: string[];
  excerpt?: string;
  imageUrl?: string;
}

// =============================================================================
// Smart Money Types
// =============================================================================

export type SmartMoneySignalType = "congress" | "options" | "darkpool" | "13f";
export type TradeDirection = "buy" | "sell" | "exchange";
export type HedgeFundAction = "new" | "increased" | "decreased" | "sold" | "unchanged";
export type PoliticalParty = "D" | "R" | "I";
export type Chamber = "House" | "Senate";
export type OptionType = "call" | "put";

export interface CongressDetails {
  politician: string;
  party: PoliticalParty;
  chamber: Chamber;
  amount_low: number;
  amount_high: number;
  asset_description?: string | null;
  transaction_date?: string | null;
  disclosure_date: string | null;
}

export interface OptionsDetails {
  option_type: OptionType;
  strike: number;
  expiry: string;
  volume: number;
  open_interest: number;
  volume_oi_ratio: number;
  implied_volatility?: number;
  premium_total?: number;
}

export interface DarkPoolDetails {
  dark_pool_percent: number;
  total_volume: number;
  dark_pool_volume: number;
  reporting_period: string;
  source_venue?: string;
}

export interface HedgeFundDetails {
  fund_name: string;
  manager: string;
  shares: number;
  value: number;
  action: HedgeFundAction;
  shares_change?: number | null;
  shares_change_pct?: number | null;
  value_change?: number | null;
  portfolio_pct?: number | null;
  filing_date: string;
  quarter: string;
}

export type SmartMoneyDetails = CongressDetails | OptionsDetails | DarkPoolDetails | HedgeFundDetails;

export interface SmartMoneySignal {
  id: string;
  type: SmartMoneySignalType;
  ticker: string;
  direction: TradeDirection;
  strength: number; // 0-1
  summary: string;
  timestamp: string;
  source: string;
  details: SmartMoneyDetails;
}

export interface SmartMoneyContext {
  signals: SmartMoneySignal[];
  congress: SmartMoneySignal[];
  options: SmartMoneySignal[];
  hedgeFunds: SmartMoneySignal[];
  lastUpdated: string;
}

// =============================================================================
// Briefing Types
// =============================================================================

export type EventImpact = "high" | "medium" | "low";

export interface EconomicEvent {
  event: string;
  time: string; // ISO datetime
  impact: EventImpact;
  actual: number | null;
  forecast: number | null;
  previous: number | null;
  unit: string;
  isReleased: boolean;
}

export type NewsPriority = "critical" | "high" | "medium" | "low";
export type NewsImpactCategory = "market_wide" | "sector" | "company" | "social" | "fed" | "unknown";

export interface BriefingNewsItem {
  headline: string;
  source: string;
  url: string | null;
  timestamp: string;
  priority?: NewsPriority;
  relevanceScore?: number;
  category?: NewsImpactCategory;
  keywords?: string[];
  tickers?: string[];
}

export interface PreMarketMover {
  ticker: string;
  companyName: string;
  price: number;
  change: number;
  changePercent: number;
  volume: number;
  previousClose: number;
  isGainer: boolean;
}

export interface EarningsAnnouncement {
  symbol: string;
  date: string; // ISO date
  hour: string; // "bmo" (before open), "amc" (after close), "" (TBD)
  timingDisplay: string; // "Before Open", "After Close", "TBD"
  year: number;
  quarter: number;
  epsEstimate: number | null;
  epsActual: number | null;
  revenueEstimate: number | null;
  revenueActual: number | null;
  isReported: boolean;
}

export type SurpriseDirection = "beat" | "miss" | "in_line";

export interface HistoricalReaction {
  eventType: string; // "NFP", "CPI", "GDP", etc.
  eventName: string; // "Nonfarm Payrolls", etc.
  eventDate: string; // ISO date
  actual: number | null;
  forecast: number | null;
  surpriseDirection: SurpriseDirection;
  spyReaction1d: number; // SPY % change next trading day
  spyReaction5d: number | null; // SPY % change over 5 days
  summary: string; // "Last NFP beat → SPY +1.2%"
}

export interface DailyBriefing {
  date: string; // ISO date
  generatedAt: string;
  eventsToday: EconomicEvent[];
  eventsUpcoming: EconomicEvent[];
  nextMajorEvent: {
    event: string;
    time: string;
    impact: EventImpact;
  } | null;
  premarketGainers: PreMarketMover[];
  premarketLosers: PreMarketMover[];
  earningsToday: EarningsAnnouncement[];
  earningsBeforeOpen: EarningsAnnouncement[];
  earningsAfterClose: EarningsAnnouncement[];
  hasEarningsToday: boolean;
  marketNews: BriefingNewsItem[];
  fedNews: BriefingNewsItem[];
  hasHighImpactToday: boolean;
  historicalContext: Record<string, HistoricalReaction>; // event_type -> reaction
}

// =============================================================================
// Backtest/Performance Types
// =============================================================================

export type TradeOutcome = "win" | "loss" | "flat";

export interface BacktestTrade {
  ticker: string;
  entryDate: string;
  exitDate: string;
  entryPrice: number;
  exitPrice: number;
  conviction: number;
  timeframe: Timeframe;
  sector: string | null;
  returnPct: number;
  benchmarkReturnPct: number;
  alpha: number;
  outcome: TradeOutcome;
  beatBenchmark: boolean;
}

export interface MonthlyReturn {
  month: string; // YYYY-MM-DD
  portfolioReturn: number;
  benchmarkReturn: number;
  numPicks: number;
  topPerformer: string | null;
  worstPerformer: string | null;
}

export interface BacktestMetrics {
  totalReturn: number;
  benchmarkReturn: number;
  alpha: number;
  hitRate: number;
  winRate: number;
  avgTradeReturn: number;
  avgAlphaPerTrade: number;
  sharpeRatio: number;
  maxDrawdown: number;
  winLossRatio: number;
}

export interface BacktestResult {
  startDate: string;
  endDate: string;
  timeframe: Timeframe;
  totalTrades: number;
  tickersAnalyzed: number;
  performance: BacktestMetrics;
  bestTrade: {
    ticker: string;
    returnPct: number;
  } | null;
  worstTrade: {
    ticker: string;
    returnPct: number;
  } | null;
  monthlyReturns: MonthlyReturn[];
  limitations: string[];
  executedAt: string;
}

export interface BacktestContext {
  short: BacktestResult | null;
  medium: BacktestResult | null;
  long: BacktestResult | null;
  lastUpdated: string;
}

// =============================================================================
// Report Types (Root)
// =============================================================================

export interface ReportMeta {
  pricesUpdatedAt?: string;
  priceUpdateMethod?: "incremental" | "full";
}

export interface FinancialReport {
  generatedAt: string; // ISO date string
  version: string;
  watchlist?: string[];

  // Optional metadata for incremental updates
  pricesUpdatedAt?: string;
  meta?: ReportMeta;

  // Macro data
  macro: MacroContext;

  // Policy screen (IPS rule 9). Personal checks D4/D5/G7 are never in this public data.
  policyScreen?: PolicyScreen;
  // Verified 13F + NANC context (optional; older reports lack it)
  smartMoneyV2?: SmartMoneyV2;

}

export interface PolicyCheck {
  code: string; // D1-D3, G1-G6
  name: string;
  result: "PASS" | "FAIL" | "N/A" | "UNKNOWN";
  value: string | null; // null for vendor-fed checks (shown live)
  source: string;
  as_of: string | null;
  /** Vendor-free note on what the check does not cover (e.g. G4's 5-yr average clause). */
  caveat?: string;
}

export interface PolicyRow {
  ticker: string;
  verdict: "PASS" | "FAIL" | "INCOMPLETE";
  reason: string;
  checks: PolicyCheck[];
  notes: string[];
  errors?: string[];
  // Long-term rank: PASS rows only, ranked against each other (1 = best). Never changes the verdict.
  rank?: number;
  rankMetrics?: Record<string, number | null>;
  rankSource?: string;
  rankNotes?: string[];
  context?: PolicyContext;
  growthFlags?: GrowthFlags; // context only; absent in older reports
  // INCOMPLETE explanation (vendor-free). "data" = a transient input is missing this run;
  // "na" = the rule can't be scored for this company.
  incompleteKind?: "data" | "na";
  incompleteWhy?: string;
  dataGaps?: string[];
  marketDataFailed?: boolean;
  // Only when no known check fails, G1/G2 pass, and just market-data checks are missing.
  availablePass?: { passed: number; known: number };
  // Row kept from the previous committed screen because this run's market data failed.
  stale?: boolean;
  staleSince?: string;
}

// Context only (IPS rule 12): never part of the verdict or the rank. Null = source failed.
export interface GrowthFlag {
  status: "FLAG" | "CLEAR" | "UNKNOWN" | "NA"; // NA: rule does not apply
  legs?: { leg: string; detail: string; asOf: string | null }[];
}

export interface GrowthFlags {
  source: string;
  asOf: string | null;
  acquired: GrowthFlag;
  cyclicalPeak: GrowthFlag;
}

export interface PolicyContext {
  insiderBuys90d: number | null; // open-market purchases (Form 4 code P)
  insiderBuyValue90d: number | null; // shares x price, for buys that have a price
  insiderSellsS90d: number | null; // open-market sales (code S)
  source: string;
  asOf: string;
  error?: string;
}

/** Stage-1 prefilter outcome (counts plus who was left out and why). */
export interface PolicyStage1 {
  universe?: number;
  stage2?: number;
  maxStage2?: number;
  stage2_dropped_by_cap?: number;
  below_growth?: number;
  unknown_growth_kept?: number;
  framesPeriod?: string;
  belowGrowth?: string[];
  droppedByCap?: string[];
  droppedByCapUnknownGrowth?: string[];
  secondaryClassesSkipped?: string[];
  [k: string]: unknown;
}

export interface PolicyHealth {
  yahooFailures: number;
  total: number;
  degraded: boolean;
  keptPrevious: number;
  secFailures?: number;
  failed?: boolean;
}

export interface PolicyScreen {
  generatedAt: string;
  rules?: string;
  thresholds?: Record<string, number | string>;
  stage1?: PolicyStage1;
  counts: Partial<Record<"PASS" | "INCOMPLETE" | "FAIL", number>>;
  health?: PolicyHealth;
  rows: PolicyRow[];
  error?: string;
}

export interface ReportSummary {
  totalPicks: number;
  totalStocks: number;
  avgConviction: number;
  topSector: Sector;
  highRiskCount: number;
  newsCount: number;
  marketTrend: Trend;
  smartMoneySignals?: number;
  congressTrades?: number;
  unusualOptions?: number;
  hedgeFundSignals?: number;
}

// =============================================================================
// Filter/Sort Types
// =============================================================================

export interface FilterState {
  timeframe: Timeframe | "all";
  sector?: Sector;
  sortBy: SortOption;
  sortOrder: "asc" | "desc";
}

export interface NewsFilterState {
  category: NewsCategory | "all";
  ticker?: string;
}

// =============================================================================
// Legacy Types (for backwards compatibility)
// =============================================================================

/** @deprecated Use FinancialReport instead */
export interface ReportData {
  generated_at: string;
  watchlist: string[];
  macro_indicators: MacroIndicator[];
  short_term_picks: StockPick[];
  medium_term_picks: StockPick[];
  long_term_picks: StockPick[];
  market_news: NewsItem[];
  company_news: NewsItem[];
  stock_metrics?: Record<string, StockMetrics>;
}

/** @deprecated Use StockDetail.fundamentals instead */
export interface StockMetrics {
  ticker: string;
  price: number;
  previous_close: number;
  change: number;
  change_percent: number;
  volume: number;
  market_cap?: number;
  pe_trailing?: number;
  pe_forward?: number;
  peg_ratio?: number;
  revenue_growth?: number;
  profit_margin?: number;
}

// =============================================================================
// Paper Trading Types
// =============================================================================

export type TradeStatus = "open" | "closed";

export interface PaperTrade {
  id: string;
  ticker: string;
  companyName: string;
  shares: number;
  entryPrice: number;
  entryDate: string; // ISO date string
  exitPrice?: number;
  exitDate?: string; // ISO date string
  status: TradeStatus;
  notes?: string;
}

export interface TradePerformance {
  trade: PaperTrade;
  currentPrice: number;
  marketValue: number;
  costBasis: number;
  pnl: number;
  pnlPercent: number;
  dayChange?: number;
  dayChangePercent?: number;
}

export interface PortfolioSummary {
  totalValue: number;
  totalCost: number;
  totalPnL: number;
  totalPnLPercent: number;
  openPositions: number;
  closedPositions: number;
  winRate: number; // % of closed trades with positive P&L
  bestTrade?: TradePerformance;
  worstTrade?: TradePerformance;
}

// =============================================================================
// Algorithm Signal Types
// =============================================================================

export type AlgorithmSignalType =
  | "long_entry"
  | "long_exit"
  | "short_entry"
  | "short_exit"
  | "stop_loss"
  | "take_profit"
  | "no_signal";

export interface IndicatorSnapshot {
  rsi?: number;
  macdLine?: number;
  macdSignal?: number;
  macdHistogram?: number;
  bbUpper?: number;
  bbMiddle?: number;
  bbLower?: number;
  atr?: number;
  sma20?: number;
  sma50?: number;
  sma200?: number;
  ema12?: number;
  ema26?: number;
  volumeSurge?: boolean;
  volumeRatio?: number;
}

export interface AlgorithmSignal {
  ticker: string;
  algorithmId: string;
  algorithmName: string;
  signalType: AlgorithmSignalType;
  confidence: number;
  priceAtSignal: number;
  timestamp: string;
  indicators: IndicatorSnapshot;
  rationale: string;
  suggestedEntry?: number;
  suggestedStop?: number;
  suggestedTarget?: number;
  metadata?: Record<string, unknown>;
}

export interface AlgorithmParameter {
  name: string;
  type: "int" | "float" | "bool";
  default: number | boolean;
  min?: number;
  max?: number;
  description: string;
}

export interface AlgorithmConfig {
  algorithmId: string;
  name: string;
  description: string;
  version: string;
  parameters: AlgorithmParameter[];
}

export interface SignalsResponse {
  ticker: string;
  signals: AlgorithmSignal[];
  currentPrice: number;
  lastUpdated: string;
}

// =============================================================================
// Algorithm Backtest Types
// =============================================================================

export interface AlgorithmBacktestRequest {
  algorithmId: string;
  tickers: string[];
  startDate: string;
  endDate: string;
  parameters?: Record<string, number | boolean>;
}

export interface AlgorithmTrade {
  ticker: string;
  entryDate: string;
  entryPrice: number;
  entrySignal: AlgorithmSignalType;
  exitDate?: string;
  exitPrice?: number;
  exitSignal?: AlgorithmSignalType;
  returnPct?: number;
  holdingDays?: number;
  indicators: IndicatorSnapshot;
}

export interface AlgorithmBacktestMetrics {
  totalReturn: number;
  benchmarkReturn: number;
  alpha: number;
  sharpeRatio: number;
  sortinoRatio: number;
  maxDrawdown: number;
  winRate: number;
  profitFactor: number;
  totalTrades: number;
  avgHoldingDays: number;
}

export interface AlgorithmBacktestResult {
  algorithmId: string;
  algorithmName: string;
  startDate: string;
  endDate: string;
  tickersTested: string[];
  performance: AlgorithmBacktestMetrics;
  signalBreakdown: {
    longEntry: number;
    longExit: number;
    shortEntry: number;
    shortExit: number;
    stopLoss: number;
    takeProfit: number;
  };
  trades: AlgorithmTrade[];
  equityCurve: { date: string; value: number }[];
}

// =============================================================================
// Smart Money v2 (verified 13F + NANC), context only
// =============================================================================

export type SmartMoneyChange = "NEW" | "ADDED" | "TRIMMED" | "SOLD_OUT" | "UNCHANGED";

export interface SmartMoneyV2Position {
  ticker: string;
  name: string;
  shares: number;
  value: number;
  weightPct: number;
  change: SmartMoneyChange;
  sharesPrev: number | null;
  changePct: number | null;
  note: string | null;
}

export interface SmartMoneyV2Fund {
  cik: number;
  name: string;
  manager: string;
  period: string;
  filed: string;
  prevPeriod: string | null;
  stale: boolean;
  top10WeightPct: number;
  positions: SmartMoneyV2Position[];
}

export interface SmartMoneyV2TickerSummary {
  holders: string[];
  added: string[];
  trimmed: string[];
  new: string[];
  soldOut: string[];
}

export interface SmartMoneyV2EtfHolding {
  ticker: string | null;
  name: string;
  weightPct: number;
}

export interface SmartMoneyV2Etf {
  asOf: string;
  filed: string;
  holdings: SmartMoneyV2EtfHolding[];
}

export interface SmartMoneyV2 {
  generatedAt: string;
  latestPeriod: string;
  coverage: { mappedValuePct: number; unmappedRows: number };
  funds: SmartMoneyV2Fund[];
  byTicker: Record<string, SmartMoneyV2TickerSummary>;
  congress: { nanc: SmartMoneyV2Etf | null; kruz: SmartMoneyV2Etf | null; note: string };
  errors: string[];
  warnings?: string[]; // data notices, not failures
}
