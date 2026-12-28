/** The product's own words, explained once. Every screen that uses one of these terms takes the
 * sentence from here, so a term means the same thing wherever it appears. */
export const GLOSSARY = {
  accuracy: {
    name: "Edge over guessing",
    text: "How much better than a coin flip the stated chances were. 0 is no better than always saying 50%, +100 is always certain and always right, below 0 is worse than guessing. It is not the share that came true: a call that says 55% and comes true adds little. It is calculated from the Brier score, the average squared gap between the probability given and what happened.",
  },
  brier: {
    name: "Brier score",
    text: "The average squared gap between the probability given and what happened. 0 is perfect and 0.25 is what always saying 50% scores. Lower is better.",
  },
  hitRate: { name: "Came true", text: "The share of scored calls where the predicted thing happened. A call given a 20% chance is expected to come true one time in five, so a low share is not a fault on its own." },
  baseline: { name: "Simple rule to beat", text: "A rule with no intelligence in it, such as \"tomorrow repeats today\". An agent is worth its cost only if it beats this." },
  target: { name: "Target", text: "The share of the whole book this strategy may invest, set by the owner." },
  effective: { name: "Adjusted target", text: "The target after the allocator moved it a little toward strategies that have done better, inside the owner's limits." },
  used: { name: "Invested", text: "The share of the whole book this strategy has in positions right now. 0% does not mean it never trades: one that sells before every close holds nothing overnight." },
  reserve: { name: "Reserve", text: "Cash the owner keeps out of reach of every strategy." },
  importance: { name: "Importance", text: "How much the news could matter to markets, from 0 to 100, as judged when it arrived. Research opens on items of 60 and above." },
  watchHitRate: { name: "Watch list hits", text: "Each theme lists things that should happen next if it is right. This is the share that did, of those whose time is up." },
  drawdown: { name: "Drawdown", text: "How far the value is below its own highest point so far." },
  sharpe: { name: "Sharpe ratio", text: "Return for the risk taken: average daily return over its variability, scaled to a year. Above 1 is good; below 0 lost money." },
  turnover: { name: "Turnover", text: "Total value traded against the money it was measured on: the whole book, or one strategy's share. 100% means that money was traded once. It says how busy the trading was, not how good." },
} as const satisfies Record<string, { name: string; text: string }>;

export type GlossaryKey = keyof typeof GLOSSARY;
