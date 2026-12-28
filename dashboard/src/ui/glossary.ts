/** The product's own words, explained once. Every screen that uses one of these terms takes the
 * sentence from here, so a term means the same thing wherever it appears. */
export const GLOSSARY = {
  accuracy: {
    name: "Compared with guessing",
    text: "Whether its stated chances were worth more than tossing a coin. The middle of the bar is a coin toss, further right is better, left is worse. Being right often is not enough: it also has to be sure when it is right and unsure when it is wrong. With fewer than 20 checked calls it is mostly luck, so no verdict is given.",
  },
  brier: {
    name: "Brier score",
    text: "The average squared gap between the probability given and what happened. 0 is perfect and 0.25 is what always saying 50% scores. Lower is better.",
  },
  hitRate: { name: "Came true", text: "How many of the calls whose time is up turned out right. A call given a 20% chance should come true one time in five, so a low count is not a fault on its own." },
  baseline: { name: "Simple rule to beat", text: "A rule with no intelligence in it, such as \"tomorrow repeats today\". An agent is worth its cost only if it beats this." },
  target: { name: "Target", text: "The share of the whole book this strategy may invest, set by the owner." },
  effective: { name: "Adjusted target", text: "The target after the allocator moved it a little toward strategies that have done better, inside the owner's limits." },
  used: { name: "Invested", text: "The share of the whole book this strategy has in positions right now. 0% does not mean it never trades: one that sells before every close holds nothing overnight." },
  reserve: { name: "Reserve", text: "Cash the owner keeps out of reach of every strategy." },
  importance: { name: "Importance", text: "How much the news could matter to markets, from 0 to 100, as judged when it arrived. Research opens on items of 60 and above." },
  watchHitRate: { name: "Watch list hits", text: "Each theme lists things that should happen next if it is right. This is the share that did, of those whose time is up." },
  drawdown: { name: "Drawdown", text: "How far the value is below its own highest point so far." },
  sharpe: { name: "Sharpe ratio", text: "Return for the risk taken: average daily return over its variability, scaled to a year. Above 1 is good; below 0 lost money." },
  turnover: { name: "Bought and sold", text: "Everything bought and sold in this period, added up. The same money can be traded many times, so this is often more than the strategy has. It says how busy the trading was, not how good." },
} as const satisfies Record<string, { name: string; text: string }>;

export type GlossaryKey = keyof typeof GLOSSARY;
