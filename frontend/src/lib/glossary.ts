/** Plain-language glossary: one source for the Help & glossary page and the <Term> tooltips. */

export interface Entry {
  id: string;
  term: string;
  /** one sentence, shown on hover */
  short: string;
  /** a fuller explanation for someone without a finance background */
  long?: string;
  example?: string;
}

export interface Section {
  title: string;
  intro?: string;
  entries: Entry[];
}

export const GLOSSARY: Section[] = [
  {
    title: "Using the platform",
    intro: "What the main pieces on the screens are.",
    entries: [
      {
        id: "document",
        term: "Document",
        short: "One item the system read: an exchange filing, a news article or a regulator release.",
        long: "Filings are what listed companies are required to tell the stock exchange (results, orders, board decisions…). News articles come from Indian business news sites through RSS and Google News. Regulator releases come from RBI and SEBI.",
      },
      {
        id: "story",
        term: "Story",
        short: "All documents about the same real-world event, grouped together.",
        long: "A company's filing, the press release and three news articles about the same order win are one story, not five. Counting stories instead of documents stops one event from being counted many times.",
      },
      {
        id: "event-type",
        term: "Event type",
        short: "What kind of thing happened: results, an order win, an acquisition, a management change and so on (22 types).",
        long: "Each story gets one main type, found by keyword rules first and a trained AI model for the rest. “Untyped” news has no clear event (for example price commentary).",
      },
      {
        id: "watchlist",
        term: "Watchlist",
        short: "Your list of stocks and sectors to follow; it decides which alerts you get.",
        long: "Add stocks (e.g. HDFCBANK) or sectors (e.g. Power), and set how picky the alerts should be (minimum relevance and confidence). Adding a stock also brings in its alerts from the last 30 days.",
      },
      {
        id: "alert",
        term: "Alert",
        short: "A notice that a story affects something on your watchlist, with relevance, confidence, tone and a direction signal.",
      },
      {
        id: "webhook",
        term: "Webhook",
        short: "A web address of your own system that receives each new alert automatically.",
        long: "The platform sends each alert to that address as JSON, signed with a secret so your system can check it really came from here. Failed deliveries are retried.",
      },
      {
        id: "search-modes",
        term: "Keyword, semantic and hybrid search",
        short: "Keyword finds your exact words; semantic finds the same meaning in other words; hybrid combines both.",
        example: "“CEO quits” in semantic mode also finds “Resignation of Managing Director and CEO”.",
      },
    ],
  },
  {
    title: "Market basics",
    entries: [
      {
        id: "nse-bse",
        term: "NSE and BSE",
        short: "India's two main stock exchanges, where listed companies' shares are traded and where they file announcements.",
      },
      {
        id: "symbol",
        term: "Symbol (ticker)",
        short: "The short code a stock trades under, e.g. RELIANCE, TCS, HDFCBANK.",
      },
      {
        id: "nifty-500",
        term: "Nifty 500",
        short: "An NSE index of India's 500 largest listed companies, about 90% of the market's total value.",
        long: "The event studies and the impact model were built and tested on these 500 companies only, because they have the cleanest price history and enough trading every day.",
      },
      {
        id: "outside-nifty-500",
        term: "Outside Nifty 500",
        short: "A smaller listed company that is not in the Nifty 500; the impact model gives it no score.",
        long: "This is not an error. The impact model was trained and checked only on Nifty 500 companies. Smaller companies trade less and move differently, so a score for them would be a number we have never tested. Their news, tone and prices are still shown; only the impact score is left out, and the card says why.",
      },
      {
        id: "index",
        term: "Index (Nifty 50, Nifty Bank…)",
        short: "One number that tracks a basket of stocks, used to see how the market or a sector moved.",
      },
      {
        id: "sector",
        term: "Sector",
        short: "A group of companies in the same line of business, e.g. Power, Healthcare, Financial Services.",
      },
      {
        id: "close",
        term: "Close (end-of-day price)",
        short: "The price a stock ended the trading day at. Prices here are end-of-day, not live.",
        long: "Prices come from the exchange's daily price file (the “bhavcopy”) and are updated every evening after 19:30 IST.",
      },
      {
        id: "bhavcopy",
        term: "Bhavcopy",
        short: "The official daily file of every stock's prices and volumes that NSE and BSE publish after market close.",
      },
      {
        id: "adjusted-price",
        term: "Adjusted price",
        short: "Past prices rescaled for splits and bonus shares, so a chart shows real gains and losses, not share-count changes.",
        example: "After a 1:1 bonus every holder has twice the shares and the price halves; adjusting old prices stops that from looking like a 50% crash.",
      },
      {
        id: "split-bonus",
        term: "Split, bonus, rights issue",
        short: "Ways a company changes its number of shares; they change the price per share without changing what the company is worth.",
      },
      {
        id: "bse-only",
        term: "BSE-only company",
        short: "A company listed only on BSE, not NSE. Its prices are BSE closes, not adjusted for splits or bonuses.",
      },
      {
        id: "volume",
        term: "Volume",
        short: "How many shares changed hands that day; the grey bars under a price chart.",
      },
    ],
  },
  {
    title: "Reading the numbers",
    intro: "Every statistic on the platform shows how many cases it is based on, so you can judge how much to trust it.",
    entries: [
      {
        id: "n",
        term: "n",
        short: "How many cases a number is based on. Bigger n means a more reliable number.",
        long: "“+0.89% (n=926)” means the average was measured over 926 past stories. An average from n=12 can be luck; from n=900 it is much more dependable.",
      },
      {
        id: "return",
        term: "Return",
        short: "How much a stock's price changed, in percent.",
      },
      {
        id: "abnormal-return",
        term: "Abnormal return (AR)",
        short: "The part of a stock's move that the overall market does not explain: the stock's own reaction.",
        long: "If the market fell 1% and the stock fell 3%, most of the 3% is not about the news. The platform estimates how this stock normally moves with the market and subtracts that, leaving the move caused by the story.",
      },
      {
        id: "car",
        term: "CAR (cumulative abnormal return)",
        short: "Abnormal returns added up over several trading days around a story.",
      },
      {
        id: "car-window",
        term: "CAR[0,+1], CAR[0,+5], CAR[−5,t]",
        short: "The days counted: [0,+1] = the story's day and the next trading day; [0,+5] = the story's day and the next five.",
        example: "Order wins: CAR[0,+1] +0.89% means stocks beat the market by about 0.9% over those two days, on average.",
      },
      {
        id: "day-0",
        term: "Day 0",
        short: "The first trading day the market could react to a story. A filing after 15:30 IST counts from the next trading day.",
      },
      {
        id: "pre-drift",
        term: "Pre-drift",
        short: "How much the stock had already moved in the five trading days before the story; a sign the news leaked or was expected.",
      },
      {
        id: "mean-median",
        term: "Mean and median",
        short: "Mean is the average; median is the middle value. The median is less affected by a few extreme cases.",
      },
      {
        id: "pct-positive",
        term: "% positive",
        short: "The share of past cases where the stock beat the market, e.g. 56% positive = 56 of every 100.",
      },
      {
        id: "ci",
        term: "95% CI (confidence interval)",
        short: "The range the true average very likely lies in. If it includes 0, the effect may be zero.",
        example: "+0.89% [+0.65, +1.14]: the real average is very likely between +0.65% and +1.14%, so clearly positive.",
      },
      {
        id: "iqr",
        term: "Interquartile range",
        short: "The range covering the middle half of past outcomes, showing how much results usually vary.",
      },
      {
        id: "market-model",
        term: "Market model",
        short: "The method that estimates how a stock normally moves with the market (Nifty 500), used to find abnormal returns.",
      },
      {
        id: "confounded",
        term: "Confounded",
        short: "Left out of the averages because another story about the same stock happened within two trading days, so the move cannot be pinned on one story.",
      },
      {
        id: "intraday",
        term: "Intraday",
        short: "Filed while the market was open (09:15–15:30 IST), so the price could react the same day.",
      },
      {
        id: "sigma",
        term: "σ (sigma, volatility)",
        short: "How much a stock usually moves on an ordinary day. A move of 2σ is unusually large for that stock.",
      },
    ],
  },
  {
    title: "News signals",
    entries: [
      {
        id: "tone",
        term: "Tone (sentiment)",
        short: "Whether a story reads as good, neutral or bad news for the company, scored from −1 (very negative) to +1 (very positive).",
        long: "A trained AI model reads the sentences about the company. Neutral is common: most filings are factual notices.",
      },
      {
        id: "tone-later",
        term: "Tone marked “later”",
        short: "The company's tone came from a document published after day 0, so the prediction model did not use it.",
      },
      {
        id: "relevance",
        term: "Relevance (0–1)",
        short: "How central the company is to the story: 1.0 = it filed the story or is in the headline; low = only mentioned in passing.",
      },
      {
        id: "mentioned",
        term: "Mentioned",
        short: "The company is named in the story itself.",
      },
      {
        id: "sector-exposure",
        term: "Sector exposure",
        short: "The company is not named, but a sector-wide story (e.g. a policy change) could affect it through its sector.",
        long: "This link is weak: in our checks, most exposed stocks did not move. It is off by default in new watchlists.",
      },
      {
        id: "coverage",
        term: "Coverage: filing only, media only, filing first, media first",
        short: "Whether a story appeared as an exchange filing, in the news, or both, and which came first.",
        long: "Labelled 48 hours after the story starts. When news came before the filing, stocks had often already moved, which the Event studies page shows.",
      },
      {
        id: "date-only",
        term: "Date only",
        short: "The news source gave a publication date but no time of day, so no exact time is shown.",
      },
    ],
  },
  {
    title: "Earnings",
    entries: [
      {
        id: "eps",
        term: "EPS (earnings per share)",
        short: "The company's profit for the quarter divided by its number of shares.",
      },
      {
        id: "sue",
        term: "SUE (earnings surprise)",
        short: "How much better or worse a company's quarterly profit was than its own past trend suggested.",
        long: "Above +0.5 is a beat, below −0.5 a miss, in between in line. It compares with the company's own history because analysts' forecasts are not freely available. Profits are adjusted for bonus and split shares.",
        example: "Beats moved +1.2% on average over two days; misses −2.0%.",
      },
      {
        id: "beat-miss",
        term: "Beat, in line, miss",
        short: "Results better than, close to, or worse than the company's own trend (see SUE).",
      },
    ],
  },
  {
    title: "Model outputs",
    entries: [
      {
        id: "impact",
        term: "Impact (P(large move))",
        short: "The model's probability that the stock makes an unusually large move (over 2σ) in the two days after the story.",
        long: "About 22% of stories lead to a large move, so 30% means somewhat more likely than usual. It says how big, not which way. The model is modest: it beats using the event type alone, but only a little.",
      },
      {
        id: "direction",
        term: "Direction signal",
        short: "Up or down, shown only when there is evidence: the direction model, an earnings surprise, or clearly positive or negative news.",
      },
      {
        id: "no-edge",
        term: "No edge",
        short: "There is no reliable evidence for up or down, so the platform does not guess.",
        long: "Many filings, such as rating reaffirmations or routine management changes, have no consistent effect on price in the past data. Professional news-analytics products also report these as neutral.",
      },
      {
        id: "p-up",
        term: "P(up)",
        short: "If a large move happens, the model's probability that it is upward.",
      },
      {
        id: "confidence",
        term: "Confidence (0–1)",
        short: "How strong the evidence behind an alert is: half the impact probability, plus agreement of similar past stories, plus how certain the event detection was.",
      },
      {
        id: "similar-stories",
        term: "Similar past stories",
        short: "Earlier stories of the same type, sector and size, and what the stock did afterwards.",
      },
      {
        id: "calibrated",
        term: "Calibrated",
        short: "Probabilities that match reality: of all cases scored 30%, about 30% actually happened.",
      },
    ],
  },
  {
    title: "Quality checks (Model & data page)",
    intro: "How we measured whether the AI parts work. Higher is better unless stated.",
    entries: [
      {
        id: "gold-set",
        term: "Gold set",
        short: "Examples labelled by hand (here by an independent AI annotator) and kept aside, used only to grade the system.",
      },
      {
        id: "precision-recall",
        term: "Precision and recall",
        short: "Precision: of what the system found, how much was right. Recall: of what it should have found, how much it found.",
      },
      {
        id: "macro-f1",
        term: "Macro-F1",
        short: "One score (0–1) combining precision and recall, averaged so rare categories count as much as common ones.",
      },
      {
        id: "auc",
        term: "AUC",
        short: "How well a model ranks cases: 0.5 is a coin flip, 1.0 perfect.",
      },
      {
        id: "pr-auc",
        term: "PR-AUC",
        short: "Like AUC, but focused on how good the top-ranked predictions are when the event is rare.",
      },
      {
        id: "brier",
        term: "Brier score",
        short: "How close the probabilities were to what happened; lower is better.",
      },
      {
        id: "ece",
        term: "ECE",
        short: "Calibration error: how far stated probabilities are from actual frequencies; lower is better.",
      },
      {
        id: "spearman",
        term: "Spearman ρ",
        short: "How well two rankings agree, from −1 to +1; here, our relevance scores against human-style ratings.",
      },
      {
        id: "p-at-5",
        term: "P@5 and MRR",
        short: "Search quality: P@5 = how many of the top 5 results are useful; MRR = how high the first useful result appears.",
      },
      {
        id: "baseline",
        term: "Baseline",
        short: "A simple method used for comparison; a model is only useful if it beats it.",
      },
    ],
  },
  {
    title: "Event types",
    entries: [
      { id: "et-results", term: "Results", short: "Quarterly or annual financial results." },
      { id: "et-order_win", term: "Order win", short: "The company won a contract or order." },
      { id: "et-acquisition", term: "Acquisition", short: "The company is buying (part of) another company." },
      { id: "et-merger", term: "Merger", short: "Companies combining, or a scheme of arrangement." },
      { id: "et-divestment", term: "Divestment", short: "The company is selling a business or a stake." },
      { id: "et-management_change", term: "Management change", short: "A director, CEO, CFO or other key person was appointed, resigned or left." },
      { id: "et-auditor_resignation", term: "Auditor resignation", short: "The company's auditor resigned, sometimes a warning sign." },
      { id: "et-credit_rating", term: "Credit rating", short: "A rating agency rated the company's debt (upgrade, downgrade, reaffirmation…)." },
      { id: "et-dividend", term: "Dividend", short: "A cash payout to shareholders." },
      { id: "et-buyback", term: "Buyback", short: "The company buys back its own shares." },
      { id: "et-bonus_split", term: "Bonus / split", short: "New shares issued free, or each share split into several." },
      { id: "et-fundraise", term: "Fundraise", short: "Raising money: new shares (QIP, preferential, rights) or debt (debentures)." },
      { id: "et-pledge", term: "Pledge", short: "Promoters pledged their shares as security for a loan, or released a pledge." },
      { id: "et-insider_trade", term: "Insider trade", short: "Company insiders or large holders bought or sold shares." },
      { id: "et-regulatory_action", term: "Regulatory action", short: "A regulator or exchange fined, warned or acted against the company." },
      { id: "et-litigation", term: "Litigation", short: "A court case or legal dispute." },
      { id: "et-capex_expansion", term: "Capex / expansion", short: "New capacity, a new plant or a big investment." },
      { id: "et-operational_disruption", term: "Operational disruption", short: "A fire, strike, shutdown or similar problem." },
      { id: "et-guidance_update", term: "Guidance / business update", short: "The company's own outlook or business update." },
      { id: "et-macro_policy", term: "Macro / policy", short: "Economy-wide or government policy news." },
      { id: "et-board_meeting_notice", term: "Board meeting notice", short: "Notice that a board meeting will happen (results usually follow)." },
      { id: "et-routine", term: "Routine", short: "A procedural filing with no market news, e.g. a trading-window closure." },
    ],
  },
];

export const TERMS: Record<string, Entry> = Object.fromEntries(GLOSSARY.flatMap((s) => s.entries.map((e) => [e.id, e])));
