import { readable } from "../portfolio/names";

/** What each scheduled job does, in a few words. A strategy's own job brings its `title`; one
 * without is named by its key. */
const JOBS: Record<string, string> = {
  heartbeat: "Worker heartbeat",
  "ingest.news": "Fetch the news",
  "bars.us": "US prices",
  "bars.in": "India prices",
  "bars.24x7": "Crypto and currency prices",
  "bars.24x7.daily": "Crypto and currency prices, daily",
  "corporate.actions": "Splits and dividends",
  "intelligence.pass": "Read the news and update themes",
  "themes.attention": "Measure attention on themes",
  score: "Score the calls that are due",
  "paper.fill": "Send or cancel waiting orders",
  "paper.fill.nse": "Fill waiting orders, India",
  "paper.fill.us": "Fill waiting orders, US",
  "paper.run": "Run the paper strategies",
  "predictions.dispatch": "Trade on new calls",
  "crypto_momentum.tick": "Crypto strategy check",
  "etf.brief": "Intraday strategies, morning brief",
  "etf.intraday": "Intraday strategies, during the day",
  "etf.flatten": "Intraday strategies, close for the day",
  "forecast.daily": "Daily forecasts",
  "review.weekly": "Weekly review",
  "review.weekly.retry": "Weekly review, second try",
};

export const jobName = (job: { key: string; title?: string }): string => job.title || JOBS[job.key] || readable(job.key);
