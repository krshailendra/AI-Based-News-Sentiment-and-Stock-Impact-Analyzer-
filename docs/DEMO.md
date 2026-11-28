# Demo script (about 2 minutes)

Start: `docker compose up --build`, or run the API, worker and `npm run dev` locally. Open http://localhost:5173.

1. **Alerts (0:00–0:25).** The feed opens on alerts for the `demo` user's watchlists (14 large caps, plus the Power and Capital Goods sectors). Point out:
   - confidence and relevance shown as numbers, with their meaning on hover;
   - the "Mentioned" and "Sector exposure" badges;
   - the predicted direction, with an arrow and a sign.

   Filter by symbol (for example `LT`) and by minimum confidence 0.4. The filters stay in the URL.
2. **Alert detail (0:25–0:50).** Open an alert. Show:
   - the "Why" text (LLM wording, numbers inserted by code);
   - "similar past stories": n, median CAR[0,+5], % positive, IQR;
   - the confidence parts table with its weights.

   Scroll to the story: the filing and article timeline in IST, the coverage label, and the affected stocks with their day-0 sentiment and realised CARs.
3. **Stock page (0:50–1:10).** Click the symbol. The adjusted candlestick chart carries event markers: shape and letter give the event group, colour gives that day's sentiment. Click a marker to open the event: extracted fields with quotes, entities, and the market reaction table. Back on the stock page, show "this stock's past reaction by event type" with n.
4. **Event studies (1:10–1:35).** Pick `order_win`: the CAR curve from −5 to +20 with its 95% band and n in the legend. Split by sentiment, then by SUE bucket for `results`. Open the "Filings vs media" tab and say plainly that the media columns have small n because GDELT history was unavailable.
5. **Search (1:35–1:45).** Search "order win railway" in hybrid mode and filter Source = Exchange filings. Highlighted snippets appear, with keyword and semantic ranks.
6. **Watchlists and webhook (1:45–2:00).** Add `HDFCBANK` to a watchlist. Register a webhook URL (for example from webhook.site); the secret is shown once. Click "Send test alert", and the delivery appears signed with `X-Signature-256` within 2 minutes.
7. **Model & data (if asked).** Impact model against its baselines (it doesn't beat the event-type base rate on 2025; this is said openly), the reliability plot, model status, data coverage, worker job runs and limitations.

Live path, for the "filing arrives → alert" claim: with the worker running during market hours (`python -m worker`), a new NSE filing for a watched stock is polled within 5 minutes and alerted with `latency_seconds` recorded. Check `/api/alerts?symbol=...` or the feed; replayed demo alerts are marked "replayed from history".
