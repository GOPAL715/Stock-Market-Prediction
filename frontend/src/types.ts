export type NiftySection =
  | "dashboard"
  | "predictions"
  | "monitoring"
  | "intelligence"
  | "accuracy"
  | "strategy";

export type NiftyHorizon = "15m" | "30m" | "60m" | "close";

export type FeedStatus = "LIVE" | "STALE" | "DISCONNECTED";

export type SignalClassification = "BULLISH" | "BEARISH" | "SIDEWAYS" | "NO_SIGNAL";

export interface PredictionSnapshot {
  symbol: string;
  horizon: NiftyHorizon;
  classification: SignalClassification;
  score: number;
  confidence: "LOW" | "MODERATE" | "HIGH";
  regime: string;
  expectedLow?: number;
  expectedHigh?: number;
  invalidationRule: string;
  sourceTs: string;
}
