# StockLens AI

A local-first stock trend, technical indicator, AI probability and out-of-sample backtest web app.

- Single-file app: `index.html`
- No backend, no API keys, no paid services
- Live quotes + daily history via Twelve Data (bring your own free API key)
- Auto-refresh quote and history
- CSV upload / paste / demo data
- Walk-forward logistic regression + backtest
- Chinese UI

## Live data

Open the app, choose **实时行情**, paste a free Twelve Data API key, enter a symbol and exchange if needed:

- US: `AAPL`
- A-share: `600519` + `SSE`
- HK: `0700` + `HKEX`

The key is stored only in the visitor's browser (`localStorage`) and sent only to `api.twelvedata.com`. The public page does not have a server-side key.

> Research and education only. Not investment advice.

Live: https://remsey-zhao.github.io/stocklens-ai/
